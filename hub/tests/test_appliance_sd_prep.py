"""D4.5.2a-4 — the guided SD-prep tool (APPLIANCE_WIFI_ONBOARDING.md §19).

The tool runs on the user's Linux host against the mounted boot FAT of a
NodeGarden card. These tests never need a card or a FAT mount: the FAT root
is a directory whose mount-table entry the test writes (with the directory's
real device numbers), and the terminal is either a scripted fake or a real
pseudo-terminal. The real /proc/self/mountinfo path is exercised too, where it
can only ever refuse.
"""

from __future__ import annotations

import base64
import contextlib
import errno
import importlib.machinery
import importlib.util
import os
import select
import shutil
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROVISIONING = REPO_ROOT / "scripts/appliance/provisioning"
TOOL_PATH = PROVISIONING / "nodegarden-sd-prep"
CODEC_PATH = PROVISIONING / "wifi_provision.py"
MARKER_PATH = PROVISIONING / "nodegarden-boot.id"


def _load_tool():
    loader = importlib.machinery.SourceFileLoader("nodegarden_sd_prep_under_test", str(TOOL_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


tool = _load_tool()
_saved_bytecode_flag = sys.dont_write_bytecode
codec = tool.load_codec()
sys.dont_write_bytecode = _saved_bytecode_flag


@pytest.fixture(autouse=True)
def _keep_the_bytecode_flag():
    """The tool turns bytecode writing off for its own process; a test run
    of it in-process must not change that for the rest of the session."""
    saved = sys.dont_write_bytecode
    yield
    sys.dont_write_bytecode = saved

ARTIFACT = "nodegarden-wifi-provision"
STAGING = "nodegarden-wifi-provision.partial"
MARKER = "nodegarden-boot.id"

SSID = " NG canary;SSID é "          # spaces at both ends, ';', non-ASCII: kept exactly
SSID_BYTES = SSID.encode("utf-8")
PSK = b" NG\\canary#PSK 9x "         # space, backslash, '#', spaces at both ends
SECRET_FORMS = (PSK, PSK.strip(), base64.b64encode(PSK), b"canary#PSK")
SSID_FORMS = (SSID_BYTES, SSID_BYTES.strip(), base64.b64encode(SSID_BYTES), b"canary;SSID")


# ── Fixtures: a mounted boot FAT, a host, a terminal ───────────


def _escape(path: bytes) -> bytes:
    out = path
    for raw, escaped in ((b"\\", b"\\134"), (b" ", b"\\040"), (b"\t", b"\\011"), (b"\n", b"\\012")):
        out = out.replace(raw, escaped)
    return out


class Card:
    """A NodeGarden boot FAT as a host would mount it."""

    def __init__(self, tmp_path: Path, marker: bytes | None = None):
        self.tmp = tmp_path
        self.root = tmp_path / "media/user/bootfs"
        self.root.mkdir(parents=True)
        (self.root / "config.txt").write_bytes(b"[all]\narm_64bit=1\n")
        (self.root / "cmdline.txt").write_bytes(b"console=tty1 root=PARTUUID=0-02 rootwait\n")
        (self.root / MARKER).write_bytes(MARKER_PATH.read_bytes() if marker is None else marker)
        self.mountinfo = tmp_path / "mountinfo"
        self.synced: list[int] = []
        self.mount()

    def mount(self, *, fstype: str = "vfat", root: str = "/", options: str = "rw,nosuid,nodev,relatime",
              mountpoint: Path | None = None, device: tuple[int, int] | None = None, after: str = ""):
        dev = os.stat(self.root).st_dev
        major, minor = device or (os.major(dev), os.minor(dev))
        point = _escape(os.fsencode(mountpoint or self.root)).decode()
        self.mountinfo.write_text(
            "22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n"
            f"105 22 {major}:{minor} {root} {point} {options} shared:60 - {fstype} /dev/sdb1 "
            "rw,uid=1000,gid=1000,fmask=0022,dmask=0022,codepage=437,iocharset=ascii,shortname=mixed\n"
            + after
        )

    @property
    def host(self):
        return tool.Host(mountinfo=str(self.mountinfo), syncfs=self.synced.append)

    def listing(self) -> dict[str, bytes]:
        return {p.name: (p.read_bytes() if p.is_file() and not p.is_symlink() else b"<other>")
                for p in self.root.iterdir()}


class FakeTerminal:
    """Scripted answers; records every prompt and whether echo was off."""

    def __init__(self, answers: list[bytes], *, interactive: bool = True, on_empty=None):
        self.answers = list(answers)
        self._interactive = interactive
        self.out: list[str] = []
        self.err: list[str] = []
        self.reads: list[tuple[str, bool, bool]] = []
        self.buffers: list[bytearray] = []
        self.quiet_depth = 0
        self.on_empty = on_empty

    def interactive(self) -> bool:
        return self._interactive

    def write(self, text: str) -> None:
        self.out.append(text)

    def error(self, text: str) -> None:
        self.err.append(text)

    @contextlib.contextmanager
    def quiet(self):
        self.quiet_depth += 1
        try:
            yield
        finally:
            self.quiet_depth -= 1

    def read_line(self, prompt: str, *, secret: bool):
        self.out.append(prompt)
        self.reads.append((prompt, secret, self.quiet_depth > 0))
        if not self.answers and self.on_empty is not None:
            self.on_empty()
            self.on_empty = None
        if not self.answers:
            raise tool.Refusal("input_closed")
        answer = self.answers.pop(0)
        if len(answer) > tool.MAX_INPUT_BYTES:
            return None
        buf = bytearray(answer)
        self.buffers.append(buf)
        return buf

    @property
    def transcript(self) -> str:
        return "".join(self.out + self.err)

    @property
    def prompts(self) -> list[str]:
        return [prompt for prompt, _, _ in self.reads]


@pytest.fixture
def card(tmp_path):
    return Card(tmp_path)


def run(card: Card, answers: list[bytes], target: str | Path | None = None, **kwargs) -> tuple[int, FakeTerminal]:
    terminal = FakeTerminal(answers, **kwargs)
    rc = tool.main(["nodegarden-sd-prep", str(card.root if target is None else target)],
                   host=card.host, terminal=terminal)
    return rc, terminal


GOOD = [b"DE", SSID_BYTES, PSK, PSK]


def _assert_no_secret(text: str | bytes) -> None:
    data = text.encode() if isinstance(text, str) else text
    for form in SECRET_FORMS + SSID_FORMS:
        assert form not in data, form


def _assert_nothing_written(card: Card, before: dict[str, bytes]) -> None:
    assert card.listing() == before
    assert card.synced == []


# ── The standard flow (§19.1, §19.2) ───────────────────────────


def test_writes_exactly_the_canonical_artifact_and_nothing_else(card):
    before = card.listing()
    rc, term = run(card, GOOD)
    assert rc == 0, term.transcript
    model = codec.WifiProvision(country="DE", ssid=SSID_BYTES, psk=PSK)
    data = (card.root / ARTIFACT).read_bytes()
    assert data == codec.encode(model)
    assert codec.parse(data) == model
    after = card.listing()
    assert after.pop(ARTIFACT) == data
    assert after == before, "marker, config.txt, cmdline.txt untouched; no staging file left"
    assert len(card.synced) == 1


def test_the_ssid_is_kept_exactly_as_typed(card):
    rc, _ = run(card, GOOD)
    assert rc == 0
    model = codec.parse((card.root / ARTIFACT).read_bytes())
    assert model.ssid == SSID_BYTES and model.ssid != SSID_BYTES.strip()
    assert model.psk == PSK


def test_prompts_are_country_ssid_and_the_password_twice_without_echo(card):
    rc, term = run(card, GOOD)
    assert rc == 0
    assert [(secret, quiet) for _, secret, quiet in term.reads] == [
        (False, False), (False, False), (True, True), (True, True),
    ]
    assert term.prompts == ["Country: ", "Network name: ", "Password: ", "Password again: "]


def test_output_shows_country_and_ssid_length_only(card):
    rc, term = run(card, GOOD)
    assert rc == 0
    text = term.transcript
    _assert_no_secret(text)
    assert f"{len(SSID_BYTES)} bytes" in text and f"a {len(SSID_BYTES)}-byte network name" in text
    assert "country DE" in text
    assert "Eject the card" in text
    # DE is the only country claimed as qualified.
    assert "Only DE is qualified for the Closed Alpha" in text


def test_password_buffers_are_cleared_after_use(card):
    rc, term = run(card, GOOD)
    assert rc == 0
    secrets = [buf for (_, secret, _), buf in zip(term.reads, term.buffers) if secret]
    assert len(secrets) == 2 and all(buf == bytearray(len(buf)) for buf in secrets)


@pytest.mark.parametrize("country", ["DE", "NL", "US"])
def test_any_codec_valid_country_is_written_as_entered(card, country):
    rc, _ = run(card, [country.encode(), SSID_BYTES, PSK, PSK])
    assert rc == 0
    assert codec.parse((card.root / ARTIFACT).read_bytes()).country == country


@pytest.mark.parametrize("ssid", ["a", "x" * 32, "é" * 16, "Wi-Fi Zuhause 5G", "\t tab and space \t"])
def test_ssid_boundaries_and_forms_are_accepted_verbatim(card, ssid):
    rc, term = run(card, [b"DE", ssid.encode(), PSK, PSK])
    assert rc == 0, term.transcript
    assert codec.parse((card.root / ARTIFACT).read_bytes()).ssid == ssid.encode()
    assert f"{len(ssid.encode())} bytes" in term.transcript


@pytest.mark.parametrize("psk", [b"12345678", b"~" * 63, b"0123456789abcdefABCDEF" * 2 + b"0123456789abcdefABCD"])
def test_psk_boundaries_are_accepted_verbatim(card, psk):
    rc, term = run(card, [b"DE", b"Net", psk, psk])
    assert rc == 0, term.transcript
    assert codec.parse((card.root / ARTIFACT).read_bytes()).psk == psk


def test_msdos_mounts_are_fat_too(card):
    card.mount(fstype="msdos")
    assert run(card, GOOD)[0] == 0


def test_a_mount_point_with_a_space_is_matched_unescaped(tmp_path):
    card = Card(tmp_path / "with space")
    assert run(card, GOOD)[0] == 0


def test_a_symlinked_parent_directory_is_resolved_to_the_mount_point(card):
    link = card.tmp / "cards"
    link.symlink_to(card.root.parent)
    rc, term = run(card, GOOD, target=link / card.root.name)
    assert rc == 0, term.transcript


# ── Prompts refuse, never normalise or default ─────────────────


@pytest.mark.parametrize("bad", [b"", b"de", b"De", b" DE", b"DE ", b"DEU", b"D", b"D1", "DÉ".encode()])
def test_country_has_no_default_and_is_never_normalised(card, bad):
    rc, term = run(card, [bad, b"DE", SSID_BYTES, PSK, PSK])
    assert rc == 0
    assert "refused: invalid_country" in term.transcript
    assert term.prompts[:2] == ["Country: ", "Country: "]
    assert codec.parse((card.root / ARTIFACT).read_bytes()).country == "DE"


@pytest.mark.parametrize("bad,code", [
    (b"", "invalid_ssid_length"),
    (b"x" * 33, "invalid_ssid_length"),
    ("é".encode() * 17, "invalid_ssid_length"),
    (b"caf\xe9", "ssid_not_utf8"),
    (b"\xff\xfe", "ssid_not_utf8"),
])
def test_ssid_refusals_reprompt(card, bad, code):
    rc, term = run(card, [b"DE", bad, SSID_BYTES, PSK, PSK])
    assert rc == 0
    assert f"refused: {code}" in term.transcript
    assert term.prompts.count("Network name: ") == 2


@pytest.mark.parametrize("bad", [b"", b"1234567", b"~" * 64, b"g" * 64, b"0" * 65, "pässwort1".encode(), b"tab\tinside"])
def test_invalid_passwords_are_refused_by_the_codec(card, bad):
    rc, term = run(card, [b"DE", b"Net", bad, bad, PSK, PSK])
    assert rc == 0
    assert "refused: invalid_psk" in term.transcript
    assert codec.parse((card.root / ARTIFACT).read_bytes()).psk == PSK
    _assert_no_secret(term.transcript)


def test_mismatched_passwords_are_asked_again(card):
    rc, term = run(card, [b"DE", b"Net", PSK, PSK + b"x", PSK, PSK])
    assert rc == 0
    assert "refused: psk_mismatch" in term.transcript
    assert term.prompts.count("Password: ") == 2
    assert all(buf == bytearray(len(buf)) for (_, s, _), buf in zip(term.reads, term.buffers) if s)
    _assert_no_secret(term.transcript)


@pytest.mark.parametrize("answers", [
    [b"de", b"de", b"de"],
    [b"DE", b"", b"", b""],
    [b"DE", b"Net", b"short", b"short", b"x", b"y", PSK, PSK + b"!"],
])
def test_three_failed_attempts_abort_without_writing(card, answers):
    before = card.listing()
    rc, term = run(card, answers)
    assert rc == tool.EXIT_REFUSED
    assert "refused: too_many_attempts" in term.transcript
    assert "nothing was written to the card" in term.transcript
    _assert_nothing_written(card, before)
    _assert_no_secret(term.transcript)


def test_an_overlong_entry_is_refused_not_truncated(card):
    rc, term = run(card, [b"DE", b"x" * (tool.MAX_INPUT_BYTES + 1), SSID_BYTES, PSK, PSK])
    assert rc == 0
    assert "refused: input_too_long" in term.transcript


@pytest.mark.parametrize("answers", [[], [b"DE"], [b"DE", b"Net"], [b"DE", b"Net", PSK]])
def test_end_of_input_aborts_without_writing(card, answers):
    before = card.listing()
    rc, term = run(card, answers)
    assert rc == tool.EXIT_REFUSED
    assert "refused: input_closed" in term.transcript
    _assert_nothing_written(card, before)
    _assert_no_secret(term.transcript)


# ── The target: the root of a mounted FAT (§19.1) ──────────────


def _refused_before_prompts(card: Card, code: str, target=None) -> FakeTerminal:
    before = card.listing()
    rc, term = run(card, GOOD, target=target)
    assert rc == tool.EXIT_REFUSED
    assert f"refused: {code}" in term.transcript, term.transcript
    assert term.reads == [], "refused before any question"
    _assert_nothing_written(card, before)
    return term


def test_a_missing_path_is_refused(card):
    _refused_before_prompts(card, "target_missing", card.tmp / "nope")


def test_a_file_is_refused(card):
    _refused_before_prompts(card, "target_not_directory", card.root / "config.txt")


def test_a_symlink_to_the_fat_root_is_refused(card):
    link = card.tmp / "bootfs-link"
    link.symlink_to(card.root)
    _refused_before_prompts(card, "target_symlink", link)


def test_a_subdirectory_of_the_fat_is_refused(card):
    (card.root / "overlays").mkdir()
    (card.root / "overlays" / MARKER).write_bytes(MARKER_PATH.read_bytes())
    _refused_before_prompts(card, "not_fat_root", card.root / "overlays")


@pytest.mark.parametrize("fstype", ["ext4", "exfat", "tmpfs", "fuseblk", "ntfs3", "vfat2"])
def test_a_non_fat_filesystem_is_refused(card, fstype):
    card.mount(fstype=fstype)
    _refused_before_prompts(card, "not_fat_root")


def test_a_bind_mount_of_a_fat_subdirectory_is_refused(card):
    card.mount(root="/overlays")
    _refused_before_prompts(card, "not_fat_root")


def test_a_mount_table_entry_for_another_device_is_refused(card):
    card.mount(device=(8, 99))
    _refused_before_prompts(card, "not_fat_root")


def test_an_unmounted_directory_is_refused(card):
    card.mount(mountpoint=card.tmp / "media/user/other")
    _refused_before_prompts(card, "not_fat_root")


def test_the_topmost_mount_decides(card):
    dev = os.stat(card.root).st_dev
    card.mount(after=f"200 105 0:77 / {card.root} rw,relatime shared:61 - tmpfs tmpfs rw\n")
    _refused_before_prompts(card, "not_fat_root")
    # A FAT mounted over another filesystem is fine.
    card.mountinfo.write_text(
        f"104 22 0:77 / {card.root} rw shared:59 - tmpfs tmpfs rw\n"
        f"105 22 {os.major(dev)}:{os.minor(dev)} / {card.root} rw,relatime shared:60 - vfat /dev/sdb1 rw\n"
    )
    assert run(card, GOOD)[0] == 0


def test_a_read_only_fat_is_refused(card):
    card.mount(options="ro,nosuid,nodev,relatime")
    _refused_before_prompts(card, "fat_read_only")


def test_a_host_without_mountinfo_is_unsupported(card):
    card.mountinfo.unlink()
    _refused_before_prompts(card, "unsupported_host")


# ── The capability marker (§19.3) ──────────────────────────────

CANONICAL = MARKER_PATH.read_bytes()


@pytest.mark.parametrize("marker,code", [
    (b"", "marker_unknown_schema"),
    (b"\xef\xbb\xbf" + CANONICAL, "marker_unknown_schema"),
    (CANONICAL.replace(b"\n", b"\r\n"), "marker_unknown_schema"),
    (CANONICAL.replace(b"capability/1", b"capability/2"), "marker_unknown_schema"),
    (CANONICAL.replace(b"provision/1", b"provision/2"), "marker_incompatible"),
    (CANONICAL.replace(b"nodegarden-appliance", b"other-product"), "marker_incompatible"),
    (CANONICAL[:-1], "marker_incompatible"),
    (CANONICAL + b"serial=00000001\n", "marker_incompatible"),
    (CANONICAL + b"\n", "marker_incompatible"),
    (CANONICAL + b"x" * (257 - len(CANONICAL)), "marker_oversize"),
])
def test_any_marker_but_the_exact_bytes_is_refused(tmp_path, marker, code):
    _refused_before_prompts(Card(tmp_path, marker=marker), code)


def test_a_missing_marker_is_refused(card):
    (card.root / MARKER).unlink()
    term = _refused_before_prompts(card, "marker_missing")
    assert "not a NodeGarden SD card" in term.transcript


def test_a_symlinked_marker_is_refused(card):
    real = card.root / "real.id"
    (card.root / MARKER).rename(real)
    (card.root / MARKER).symlink_to(real.name)
    _refused_before_prompts(card, "marker_unsafe")


def test_a_directory_marker_is_refused(card):
    (card.root / MARKER).unlink()
    (card.root / MARKER).mkdir()
    _refused_before_prompts(card, "marker_unsafe")


def test_a_fifo_marker_is_refused_without_blocking(card):
    (card.root / MARKER).unlink()
    os.mkfifo(card.root / MARKER)
    started = time.monotonic()
    _refused_before_prompts(card, "marker_unsafe")
    assert time.monotonic() - started < 5


def test_the_expected_marker_is_the_canonical_file():
    assert tool.expected_marker(codec) == CANONICAL
    assert tool.MARKER_SCHEMA == "nodegarden-boot-fat-capability/1"


# ── An existing artifact (§19.1 Replacement) ───────────────────


@pytest.fixture
def opened(monkeypatch):
    """Every name os.open is asked for, with its flags."""
    calls: list[tuple[str, int]] = []
    real_open = os.open

    def spy(path, flags, *args, **kwargs):
        calls.append((os.fsdecode(path), flags))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    return calls


def test_an_existing_artifact_is_kept_unless_replacement_is_confirmed(card, opened):
    (card.root / ARTIFACT).write_bytes(b"previous artifact\n")
    inode = (card.root / ARTIFACT).stat().st_ino
    before = card.listing()
    rc, term = run(card, [b"no"] + GOOD)
    assert rc == tool.EXIT_REFUSED
    assert "refused: not_replaced" in term.transcript
    assert term.prompts == ["Replace them? Type yes to replace: "], "no credential was asked for"
    _assert_nothing_written(card, before)
    assert (card.root / ARTIFACT).stat().st_ino == inode
    assert ARTIFACT not in [name for name, _ in opened], "never read"


@pytest.mark.parametrize("answer", [b"yes", b"y"])
def test_a_confirmed_replacement_writes_the_new_artifact(card, opened, answer):
    (card.root / ARTIFACT).write_bytes(b"previous artifact\n")
    rc, term = run(card, [answer] + GOOD)
    assert rc == 0, term.transcript
    assert codec.parse((card.root / ARTIFACT).read_bytes()).ssid == SSID_BYTES
    assert ARTIFACT not in [name for name, _ in opened], "never read, only renamed over"


@pytest.mark.parametrize("answer", [b"", b"YES", b"yes ", b"ja", b"n"])
def test_only_yes_replaces(card, answer):
    (card.root / ARTIFACT).write_bytes(b"previous artifact\n")
    rc, _ = run(card, [answer] + GOOD)
    assert rc == tool.EXIT_REFUSED
    assert (card.root / ARTIFACT).read_bytes() == b"previous artifact\n"


def test_an_artifact_that_appears_during_the_questions_needs_confirmation(card):
    terminal_answers = list(GOOD)
    term = FakeTerminal(terminal_answers + [b"no"])
    original = term.read_line

    def read_line(prompt, *, secret):
        line = original(prompt, secret=secret)
        if prompt == "Password again: ":
            (card.root / ARTIFACT).write_bytes(b"written meanwhile\n")
        return line

    term.read_line = read_line
    rc = tool.main(["nodegarden-sd-prep", str(card.root)], host=card.host, terminal=term)
    assert rc == tool.EXIT_REFUSED
    assert (card.root / ARTIFACT).read_bytes() == b"written meanwhile\n"
    assert STAGING not in card.listing()


def test_a_non_file_artifact_is_refused(card):
    (card.root / ARTIFACT).mkdir()
    _refused_before_prompts(card, "artifact_not_regular")


def test_a_stale_staging_file_is_removed_never_read(card, opened):
    (card.root / STAGING).write_bytes(b"half a credential")
    rc, _ = run(card, GOOD)
    assert rc == 0
    assert STAGING not in card.listing()
    staging_opens = [flags for name, flags in opened if name == STAGING]
    assert staging_opens and all(flags & os.O_CREAT and flags & os.O_EXCL for flags in staging_opens)


def test_a_non_file_staging_name_is_refused(card):
    (card.root / STAGING).mkdir()
    _refused_before_prompts(card, "staging_not_regular")


# ── Atomic write and its failures (§19.2) ──────────────────────


def test_the_write_is_staged_fsynced_renamed_and_flushed_in_order(card, monkeypatch):
    events: list[tuple] = []
    real = {name: getattr(os, name) for name in ("open", "fsync", "rename", "unlink", "close")}
    staged: set[int] = set()

    def open_(path, flags, *args, **kwargs):
        fd = real["open"](path, flags, *args, **kwargs)
        if os.fsdecode(path) == STAGING:
            staged.add(fd)
            events.append(("create", flags & (os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW)))
        return fd

    def fsync(fd):
        events.append(("fsync", "staging" if fd in staged else "other"))
        return real["fsync"](fd)

    def rename(src, dst, **kwargs):
        events.append(("rename", os.fsdecode(src), os.fsdecode(dst)))
        return real["rename"](src, dst, **kwargs)

    def unlink(path, **kwargs):
        events.append(("unlink", os.fsdecode(path)))
        return real["unlink"](path, **kwargs)

    for name, fn in (("open", open_), ("fsync", fsync), ("rename", rename), ("unlink", unlink)):
        monkeypatch.setattr(os, name, fn)
    host = tool.Host(mountinfo=str(card.mountinfo), syncfs=lambda fd: events.append(("syncfs",)))
    term = FakeTerminal(GOOD)
    assert tool.main(["x", str(card.root)], host=host, terminal=term) == 0
    assert events == [
        ("unlink", STAGING),
        ("create", os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW),
        ("fsync", "staging"),
        ("rename", STAGING, ARTIFACT),
        ("fsync", "other"),   # the FAT root directory
        ("syncfs",),
    ]


@pytest.mark.parametrize("step,err", [
    ("write", errno.ENOSPC), ("fsync", errno.EIO), ("rename", errno.EIO), ("create", errno.EROFS),
])
def test_a_failed_write_removes_the_staging_file_and_keeps_the_prior_artifact(card, monkeypatch, step, err):
    (card.root / ARTIFACT).write_bytes(b"previous artifact\n")
    staged: set[int] = set()
    real_open, real_write, real_fsync, real_rename = os.open, os.write, os.fsync, os.rename

    def fail():
        raise OSError(err, os.strerror(err))

    def open_(path, flags, *args, **kwargs):
        if os.fsdecode(path) == STAGING and step == "create":
            fail()
        fd = real_open(path, flags, *args, **kwargs)
        if os.fsdecode(path) == STAGING:
            staged.add(fd)
        return fd

    def write(fd, data):
        if fd in staged and step == "write":
            fail()
        return real_write(fd, data)

    def fsync(fd):
        if fd in staged and step == "fsync":
            fail()
        return real_fsync(fd)

    def rename(*args, **kwargs):
        if step == "rename":
            fail()
        return real_rename(*args, **kwargs)

    for name, fn in (("open", open_), ("write", write), ("fsync", fsync), ("rename", rename)):
        monkeypatch.setattr(os, name, fn)
    rc, term = run(card, [b"yes"] + GOOD)
    assert rc == tool.EXIT_REFUSED
    assert f"refused: write_failed ({errno.errorcode[err]})" in term.transcript
    assert "Run the tool again before using the card" in term.transcript
    assert (card.root / ARTIFACT).read_bytes() == b"previous artifact\n"
    assert STAGING not in card.listing()
    _assert_no_secret(term.transcript)


def test_the_self_check_must_read_back_the_model(card, monkeypatch):
    class Lying:
        def __getattr__(self, name):
            return getattr(codec, name)

        @staticmethod
        def parse(data):
            return codec.WifiProvision(country="NL", ssid=b"other", psk=b"other-psk")

    monkeypatch.setattr(tool, "load_codec", lambda: Lying())
    before = card.listing()
    rc, term = run(card, GOOD)
    assert rc == tool.EXIT_REFUSED
    assert "refused: self_check_failed" in term.transcript
    _assert_nothing_written(card, before)


def test_a_marker_that_vanishes_before_the_write_stops_it(card):
    term = FakeTerminal(GOOD, on_empty=None)
    original = term.read_line

    def read_line(prompt, *, secret):
        line = original(prompt, secret=secret)
        if prompt == "Password again: ":
            (card.root / MARKER).unlink()
        return line

    term.read_line = read_line
    rc = tool.main(["x", str(card.root)], host=card.host, terminal=term)
    assert rc == tool.EXIT_REFUSED
    assert "refused: marker_missing" in term.transcript
    assert ARTIFACT not in card.listing() and STAGING not in card.listing()


# ── argv, terminal, environment (§19.1 Invocation) ─────────────


def _cli(*args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL_PATH), *args], capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=60, **kwargs)


def test_help_and_version():
    result = _cli("--help")
    assert result.returncode == 0 and b"usage: nodegarden-sd-prep <FAT-root>" in result.stdout
    result = _cli("--version")
    assert result.returncode == 0
    assert result.stdout == b"nodegarden-sd-prep: writes nodegarden-wifi-provision/1; " \
                            b"requires nodegarden-boot-fat-capability/1\n"


@pytest.mark.parametrize("args", [
    [], ["/media/a", "/media/b"], ["--password=hunter2-canary"], ["-p", "hunter2-canary"],
    ["--psk", "hunter2-canary"], ["--country=DE"], [""], ["--ssid=canary-net", "/media/a"],
])
def test_argv_is_only_the_fat_root(args):
    result = _cli(*args)
    assert result.returncode == tool.EXIT_USAGE
    assert b"usage:" in result.stderr
    assert b"hunter2-canary" not in result.stdout + result.stderr, "an argument is never echoed"
    assert b"canary-net" not in result.stdout + result.stderr


def test_without_a_terminal_the_tool_refuses_before_anything_else(card):
    before = card.listing()
    result = subprocess.run([sys.executable, str(TOOL_PATH), str(card.root)], capture_output=True,
                            input=b"DE\nNet\npassword1\npassword1\n", timeout=60)
    assert result.returncode == tool.EXIT_REFUSED
    assert b"refused: no_terminal" in result.stderr
    assert card.listing() == before


def test_the_tool_reads_no_environment_and_reimplements_no_codec():
    source = TOOL_PATH.read_text()
    for forbidden in ("os.environ", "getenv", "input(", "getpass", "readline", "subprocess",
                      "shell=True", "base64", "b64", "logging", "tempfile", "print("):
        assert forbidden not in source, forbidden
    assert source.startswith("#!/usr/bin/python3 -IB\n")
    assert os.access(TOOL_PATH, os.X_OK)
    assert tool.CODEC_PATH == CODEC_PATH, "the canonical codec, by sibling path"
    for name in ("WifiProvision", "encode", "parse", "ProvisionError", "SCHEMA"):
        assert f"codec.{name}" in source
    assert tool.ARTIFACT_NAME == ARTIFACT and tool.STAGING_NAME == STAGING and tool.MARKER_NAME == MARKER


def test_refusals_carry_fixed_text_only():
    for code, text in tool.REFUSALS.items():
        refusal = tool.Refusal(code)
        assert refusal.args == (code,)
    with pytest.raises(AssertionError):
        tool.Refusal("free text")


# ── A real terminal: no echo, restored echo, real mount table ──


class Pty:
    def __init__(self):
        self.master, self.slave = os.openpty()
        self.seen = bytearray()

    def expect(self, needle: bytes, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while needle not in self.seen:
            left = deadline - time.monotonic()
            assert left > 0, f"timed out waiting for {needle!r}; got {bytes(self.seen)!r}"
            ready, _, _ = select.select([self.master], [], [], left)
            if ready:
                try:
                    chunk = os.read(self.master, 4096)
                except OSError:
                    break
                self.seen += chunk

    def drain(self) -> None:
        while select.select([self.master], [], [], 0.2)[0]:
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                return
            if not chunk:
                return
            self.seen += chunk

    def send(self, line: bytes) -> None:
        os.write(self.master, line + b"\n")

    def close(self) -> None:
        for fd in (self.master, self.slave):
            with contextlib.suppress(OSError):
                os.close(fd)


@pytest.fixture
def pty_pair():
    pair = Pty()
    yield pair
    pair.close()


def _in_thread(card: Card, pty: Pty) -> tuple[threading.Thread, list[int]]:
    result: list[int] = []
    terminal = tool.Terminal(pty.slave, pty.slave, pty.slave)
    thread = threading.Thread(
        target=lambda: result.append(tool.main(["x", str(card.root)], host=card.host, terminal=terminal)),
        daemon=True,
    )
    thread.start()
    return thread, result


def test_on_a_real_terminal_the_password_is_never_echoed(card, pty_pair):
    thread, result = _in_thread(card, pty_pair)
    pty_pair.expect(b"Country: ")
    pty_pair.send(b"DE")
    pty_pair.expect(b"Network name: ")
    pty_pair.send(SSID_BYTES)
    pty_pair.expect(b"Password: ")
    pty_pair.send(PSK)
    pty_pair.expect(b"Password again: ")
    pty_pair.send(PSK)
    thread.join(20)
    pty_pair.drain()
    assert result == [0], bytes(pty_pair.seen)
    transcript = bytes(pty_pair.seen)
    assert SSID_BYTES in transcript, "the SSID is visible input"
    for form in SECRET_FORMS:
        assert form not in transcript, form
    assert termios.tcgetattr(pty_pair.slave)[3] & termios.ECHO, "echo restored"
    model = codec.parse((card.root / ARTIFACT).read_bytes())
    assert (model.ssid, model.psk) == (SSID_BYTES, PSK)


def test_end_of_input_at_the_password_restores_echo(card, pty_pair):
    thread, result = _in_thread(card, pty_pair)
    pty_pair.expect(b"Country: ")
    pty_pair.send(b"DE")
    pty_pair.expect(b"Network name: ")
    pty_pair.send(b"Net")
    pty_pair.expect(b"Password: ")
    os.write(pty_pair.master, b"\x04")  # Ctrl-D on an empty line
    thread.join(20)
    pty_pair.drain()
    assert result == [tool.EXIT_REFUSED]
    assert b"refused: input_closed" in pty_pair.seen
    assert termios.tcgetattr(pty_pair.slave)[3] & termios.ECHO
    assert ARTIFACT not in card.listing()


def test_the_real_mount_table_refuses_a_non_fat_directory(tmp_path, pty_pair):
    """The script itself, on a terminal, against this host's own
    /proc/self/mountinfo: a test directory is never the root of a FAT."""
    target = tmp_path / "bootfs"
    target.mkdir()
    (target / MARKER).write_bytes(CANONICAL)
    proc = subprocess.Popen([sys.executable, str(TOOL_PATH), str(target)],
                            stdin=pty_pair.slave, stdout=pty_pair.slave, stderr=pty_pair.slave)
    assert proc.wait(60) == tool.EXIT_REFUSED
    pty_pair.drain()
    assert b"refused: not_fat_root" in pty_pair.seen
    assert b"Country" not in pty_pair.seen
    assert sorted(p.name for p in target.iterdir()) == [MARKER]


def test_no_bytecode_or_other_host_file_is_written(tmp_path, pty_pair):
    kit = tmp_path / "kit"
    kit.mkdir()
    for path in (TOOL_PATH, CODEC_PATH):
        shutil.copy2(path, kit / path.name)
    target = tmp_path / "bootfs"
    target.mkdir()
    assert subprocess.run([sys.executable, str(kit / TOOL_PATH.name), "--version"],
                          capture_output=True, timeout=60).returncode == 0
    proc = subprocess.Popen([sys.executable, str(kit / TOOL_PATH.name), str(target)],
                            stdin=pty_pair.slave, stdout=pty_pair.slave, stderr=pty_pair.slave,
                            cwd=tmp_path)
    assert proc.wait(60) == tool.EXIT_REFUSED
    assert sorted(p.name for p in kit.iterdir()) == sorted([TOOL_PATH.name, CODEC_PATH.name])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bootfs", "kit"]
