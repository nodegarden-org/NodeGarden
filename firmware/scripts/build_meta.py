#
# build_meta.py — build identity, and the removal of build-machine identity.
#
# Runs as a PlatformIO "pre" script. Two jobs:
#
#   1. FW_BUILD_HASH as a compile define. Reported to the hub in
#      hardware_info / status payloads, for diagnostics + OTA traceability.
#      A diagnostic nicety, NOT an infrastructure dependency, so it degrades
#      gracefully: no git / not a repo -> "nogit", uncommitted -> "-dirty".
#
#   2. -ffile-prefix-map, so the compiled binary does not say whose computer
#      built it. See below — that one is a distribution property, not a nicety.
#
# THE LABEL IS NOT THE IDENTITY
# -----------------------------
# The identity of an artifact is the SHA-256 of its complete .bin
# (docs/OTA_IMPLEMENTATION_CONTRACT.md §3). FW_VERSION + FW_BUILD_HASH are
# labels the running firmware reports about itself. They are only useful if
# two different binaries do not report the same pair, so the label carries
# every build input this script can see that changes the bytes:
#
#   <git short hash>            the commit
#   -dirty                      tracked changes anywhere in the repo, staged
#                               OR unstaged, or untracked (not ignored) files
#                               inside the firmware project, which the build
#                               globs into the image
#   +dev                        a non-release build (no NG_RELEASE_BUILD): it
#                               may compile include/dev_secrets.h, so it is not
#                               the release image of that commit even when the
#                               tree is clean
#
# A release build (env:esp32-node-release) from a clean tree is exactly the
# short hash, as before — the tracked seed's label scheme does not change.
# Before this, env:esp32-node and env:esp32-node-release of one commit both
# reported "0.1.0"/"<hash>" while their bytes differed.
#
# Still NOT captured, by design: toolchain, framework and library versions
# (pinned in platformio.ini instead) and the content of ignored files other
# than through +dev. Two builds with the same label are therefore not proven
# identical; only the SHA-256 proves that.
#
# THE IDENTITY MACROS ARE RESERVED
# --------------------------------
# FW_VERSION (include/config.h) and FW_BUILD_HASH (this script) are the only
# definitions allowed. A second -D FW_BUILD_HASH=... from build_flags,
# build_src_flags, PLATFORMIO_BUILD_FLAGS or any other route used to win on
# the compiler command line with nothing but a "redefined" warning, so a
# release could embed "manual" while its manifest said the commit hash. Now:
#
#   1. before compilation, this script refuses any -D/-U of a reserved macro
#      in every flag variable PlatformIO feeds the compiler (and their
#      PLATFORMIO_* environment variables), any build_unflags entry naming
#      one, and any #define/#undef of one in the project sources other than
#      the two in include/config.h;
#   2. include/config.h #errors if FW_VERSION arrives already defined;
#   3. after linking, ota_slot_gate.py reads the identity record compiled into
#      the image (src/build_identity.cpp) and fails unless it equals what this
#      build claims — the check on the actual bytes, whatever route an
#      override took. export_release.py checks it again before publishing.
#
import os
import re
import subprocess

Import("env")  # noqa: F821  (provided by PlatformIO/SCons)

RELEASE_DEFINE = "NG_RELEASE_BUILD"
DEV_SUFFIX = "+dev"
DIRTY_SUFFIX = "-dirty"

RESERVED_MACROS = ("FW_BUILD_HASH", "FW_VERSION")
# The symbol of the identity record; kept by the linker (--gc-sections would
# drop an unreferenced array) so ota_slot_gate.py can find it in the .bin.
IDENTITY_SYMBOL = "ng_fw_identity"
# The NGFWID2 record of the same file (OTA F1-B0 §10.3, D-8).
IDENTITY2_SYMBOL = "ng_fw_identity2"
# Flag variables PlatformIO turns into compiler options, and the environment
# variables it reads into them.
_FLAG_VARS = ("BUILD_FLAGS", "SRC_BUILD_FLAGS", "CPPDEFINES", "CCFLAGS",
              "CFLAGS", "CXXFLAGS", "ASFLAGS", "ASPPFLAGS", "CPPFLAGS")
_FLAG_ENVVARS = ("PLATFORMIO_BUILD_FLAGS", "PLATFORMIO_BUILD_SRC_FLAGS",
                 "PLATFORMIO_SRC_BUILD_FLAGS")
_UNFLAG_VARS = ("BUILD_UNFLAGS",)
_UNFLAG_ENVVARS = ("PLATFORMIO_BUILD_UNFLAGS",)
# The only definitions of the reserved macros the sources may contain.
_ALLOWED_SOURCE_DEFINES = {
    ("include/config.h", "define", "FW_VERSION"),
    ("include/config.h", "define", "FW_BUILD_HASH"),   # "unknown" fallback
}
_SOURCE_DIRS = ("src", "include", "lib")
_SOURCE_SUFFIXES = (".h", ".hh", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".ino", ".S")


def _flag_texts(value, cppdefines=False):
    """Every flag string in a flag variable. In CPPDEFINES a bare NAME,
    NAME=value, a (NAME, value) pair or a dict key is a definition."""
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, dict):
        items = [(key,) for key in value]
    else:
        items = list(value)
    texts = []
    for item in items:
        if isinstance(item, dict):
            texts += ["-D%s" % key for key in item]
        elif isinstance(item, (tuple, list)):
            if cppdefines and item:
                texts.append("-D%s" % item[0])
            else:
                for sub in item:
                    texts += _flag_texts(sub, cppdefines)
        else:
            text = str(item)
            texts.append("-D" + text if cppdefines and not text.startswith("-")
                         else text)
    return texts


# "-DNAME", "-D NAME=...", "-UNAME" anywhere in a flag string.
_RESERVED_DEFINE = re.compile(
    r"(?:^|\s)-[DU]\s*(%s)(?==|\s|$)" % "|".join(RESERVED_MACROS))


def reserved_overrides(sources):
    """[(source, macro)] for every external -D/-U of a reserved macro.

    sources: {name: flag value}. Pure, so the tests can pin it.
    """
    found = []
    for name, value in sources.items():
        for text in _flag_texts(value, cppdefines=(name == "CPPDEFINES")):
            for match in _RESERVED_DEFINE.finditer(text):
                found.append((name, match.group(1)))
    return found


def reserved_unflags(sources):
    """[(source, macro)] for build_unflags entries that name one at all."""
    found = []
    for name, value in sources.items():
        for text in _flag_texts(value):
            for macro in RESERVED_MACROS:
                if re.search(r"(?:(?<![A-Za-z0-9_])|(?<=-D)|(?<=-U))%s(?![A-Za-z0-9_])"
                             % macro, text):
                    found.append((name, macro))
    return found


_SOURCE_DEFINE = re.compile(
    r"^\s*#\s*(define|undef)\s+(%s)\b" % "|".join(RESERVED_MACROS), re.M)


def reserved_source_definitions(project_dir):
    """[(relative path, directive, macro)] not in the allowed set."""
    found = []
    for top in _SOURCE_DIRS:
        root = os.path.join(project_dir, top)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for filename in sorted(filenames):
                if not filename.endswith(_SOURCE_SUFFIXES):
                    continue
                path = os.path.join(dirpath, filename)
                rel = os.path.relpath(path, project_dir).replace(os.sep, "/")
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                for directive, macro in _SOURCE_DEFINE.findall(text):
                    if (rel, directive, macro) not in _ALLOWED_SOURCE_DEFINES:
                        found.append((rel, directive, macro))
    return found


def require_reserved_identity(env, environ=os.environ):
    """Refuse to build when anything but this script defines the identity."""
    flags = {name: env.get(name) for name in _FLAG_VARS}
    flags.update({name: environ.get(name) for name in _FLAG_ENVVARS})
    unflags = {name: env.get(name) for name in _UNFLAG_VARS}
    unflags.update({name: environ.get(name) for name in _UNFLAG_ENVVARS})
    problems = ["%s defines/undefines %s" % hit for hit in reserved_overrides(flags)]
    problems += ["%s strips %s" % hit for hit in reserved_unflags(unflags)]
    problems += ["%s: #%s %s" % hit
                 for hit in reserved_source_definitions(env.subst("$PROJECT_DIR"))]
    if problems:
        raise SystemExit(
            "[build_meta] REFUSING TO BUILD: FW_VERSION and FW_BUILD_HASH are "
            "reserved build identity macros; only include/config.h "
            "(FW_VERSION) and scripts/build_meta.py (FW_BUILD_HASH) may "
            "define them. Found: %s" % "; ".join(sorted(set(problems))))


def _git(*args, cwd=None):
    return subprocess.check_output(
        ["git", *args], stderr=subprocess.DEVNULL, cwd=cwd
    ).decode().strip()


def git_state(project_dir):
    """(short_hash, dirty) for the checkout containing project_dir.

    (None, None) when there is no usable git checkout: unknown is not clean.
    """
    try:
        head = _git("rev-parse", "--short", "HEAD", cwd=project_dir)
        # Against HEAD, so staged changes count as well as unstaged ones.
        # `git diff --quiet` alone compares the worktree with the index and
        # misses a change that has been `git add`ed.
        tracked = subprocess.call(
            ["git", "diff", "--quiet", "HEAD", "--"],
            stderr=subprocess.DEVNULL, cwd=project_dir) != 0
        untracked = _git("ls-files", "--others", "--exclude-standard", "--",
                         ".", cwd=project_dir)
    except Exception:
        return None, None
    return head, bool(tracked or untracked)


def build_label(head, dirty, release):
    """The FW_BUILD_HASH label for one build. Pure, so tests can pin it."""
    if head is None:
        label = "nogit"
    else:
        label = head + (DIRTY_SUFFIX if dirty else "")
    return label if release else label + DEV_SUFFIX


# "-D NG_RELEASE_BUILD", "-DNG_RELEASE_BUILD=1", ... as build_flags spell it.
_RELEASE_FLAG = re.compile(
    r"(?:^|\s)-D\s*%s(?:=\S*)?(?=\s|$)" % RELEASE_DEFINE)


def defines_release(build_flags):
    """Whether build_flags define NG_RELEASE_BUILD, the define main.cpp and
    export_release.py branch on."""
    return any(_RELEASE_FLAG.search(str(flag)) for flag in build_flags)


require_reserved_identity(env)  # noqa: F821  — before anything is defined
_head, _dirty = git_state(env.subst("$PROJECT_DIR"))  # noqa: F821
_release = defines_release(env.get("BUILD_FLAGS", []))  # noqa: F821
h = build_label(_head, _dirty, _release)
print("[build_meta] FW_BUILD_HASH = %s" % h)
# StringifyMacro handles the C-string quoting/escaping correctly.
env.Append(CPPDEFINES=[("FW_BUILD_HASH", env.StringifyMacro(h))])  # noqa: F821
# Keep the identity record (src/build_identity.cpp) through --gc-sections.
env.Append(LINKFLAGS=["-Wl,--undefined=%s" % IDENTITY_SYMBOL])  # noqa: F821
env.Append(LINKFLAGS=["-Wl,--undefined=%s" % IDENTITY2_SYMBOL])  # noqa: F821

# Hand the same values to export_release.py rather than letting it re-derive
# them. The released manifest must describe the binary that was actually
# compiled, so both must come from this one build context. NG_FW_GIT_DIRTY is
# None when the git state is unknown, which export_release.py refuses.
env["NG_FW_BUILD_HASH"] = h  # noqa: F821
env["NG_FW_GIT_DIRTY"] = _dirty  # noqa: F821


# ── Build paths are not part of the firmware ──────────────────
#
# An Arduino build compiles the framework's own C/C++ sources, and their
# assert/log macros expand __FILE__ into the image. Because PlatformIO keeps
# those sources under the developer's home directory, the released binary
# ended up carrying strings like
#
#     /home/<developer>/.platformio/packages/framework-arduinoespressif32/...
#
# That is not a credential, but it is the name of the machine that built an
# artifact NodeGarden hands to strangers, and it has no business being there.
# It is also pure noise for reproducibility: the same source built by two
# people produced different bytes for no reason anyone cares about.
#
# -ffile-prefix-map rewrites the prefix at compile time, so __FILE__ — and the
# debug info — carry a stable, machine-independent path instead. GCC 8 and
# later support it; the ESP32 toolchain is GCC 8.4.
#
# The prefixes come from PlatformIO's own environment rather than being
# written out here, which is what makes this work on any machine and in CI
# without anybody editing a path.
#
#   $PROJECT_CORE_DIR  ~/.platformio      -> /pio
#   $PROJECT_DIR       <repo>/firmware    -> /nodegarden/firmware
#
# CCFLAGS reaches both the C and C++ compile lines, and PlatformIO clones this
# environment to build the framework and every lib_deps library, so the remap
# applies to all of them and not only to NodeGarden's own sources.
#
# hub/tests/test_release_scanners.py scans the released binary for developer
# home paths, so a regression here fails the release rather than shipping.
_PREFIX_MAPS = (
    (env.subst("$PROJECT_CORE_DIR"), "/pio"),          # noqa: F821
    (env.subst("$PROJECT_DIR"), "/nodegarden/firmware"),  # noqa: F821
)

_maps = []
for _real, _stable in _PREFIX_MAPS:
    if not _real:
        continue
    _real = os.path.realpath(_real)
    _maps.append("-ffile-prefix-map=%s=%s" % (_real, _stable))

if _maps:
    env.Append(CCFLAGS=_maps, ASFLAGS=_maps)  # noqa: F821
    print("[build_meta] file prefix maps: %s" % " ".join(_maps))
