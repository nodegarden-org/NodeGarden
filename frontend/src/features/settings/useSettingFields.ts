import { useLayoutEffect, useRef } from "react";
import { skipToken, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { nextSettingsRead, type getSettings, type HubSetting } from "../../api/settings";
import { settingsKeys, useSettings } from "../../hooks/useSettings";
import { checkStoredValue, writeSetting, type SettingResult } from "./settingWrite";
import type { SettingValue } from "./settingsFieldModel";

type List = Awaited<ReturnType<typeof getSettings>>;
type Operation = {
  generation: number;
  kind: "saving" | "reading" | SettingResult["kind"];
  target: SettingValue;
  current: HubSetting;
  warning?: string;
};
type Operations = Record<string, Operation>;
const operationsKey = [...settingsKeys.all, "field-writes"];

// A list and a single-key read can arrive in either order. Compare their
// start order per key. A delayed read of A never supplies a value for B.
export function fieldState(key: string, list: List | undefined, operations: Operations):
  Partial<Operation> & { pending: boolean } {
  const operation = operations[key];
  const rows = list?.items.filter(row => row.setting_key === key);
  const listed = rows?.length === 1 && ["number", "string", "boolean"].includes(typeof rows[0].value)
    ? rows[0] : undefined;
  if (!operation) return { current: listed, pending: false };
  const pending = operation.kind === "saving" || operation.kind === "reading";
  if (pending || !list || operation.generation >= list.generation) return { ...operation, pending };

  let kind = operation.kind;
  if (listed && kind === "conflict") kind = "changed";
  if (listed && (kind === "unknown" || kind === "confirmed" || kind === "observed")) {
    if (listed.value !== operation.target || listed.unsupported_value) kind = "changed";
    else if (kind === "unknown" || listed.updated_at !== operation.current.updated_at) kind = "observed";
  }
  return { ...operation, kind, current: listed, pending };
}

// Synchronous check-and-lock in this tab's QueryClient. Operations belong to
// the client, not a mounted component. No queued/retried offline mutations.
export async function runFieldOperation(
  client: QueryClient,
  seen: HubSetting,
  online: () => boolean,
  edit?: { value: SettingValue; confirmation?: { from: number; to: number } },
) {
  const key = seen.setting_key;
  const list = () => client.getQueryData<List>(settingsKeys.list());
  const previous = fieldState(key, list(), client.getQueryData<Operations>(operationsKey) ?? {});
  if (!online() || previous.pending || previous.current?.value !== seen.value) return;
  const checkOnly = previous.kind === "unknown" || previous.kind === "conflict";
  if (edit ? checkOnly : !checkOnly) return;
  const target = edit ? edit.value : previous.target;
  if (target === undefined) return;
  const report = (operation: Operation) => client.setQueryData<Operations>(
    operationsKey, old => ({ ...old, [key]: operation }),
  );
  const operation = { generation: nextSettingsRead(), current: seen, target };
  report({ ...operation, kind: edit ? "saving" : "reading" });

  let result = edit
    ? await writeSetting(seen, target, edit.confirmation, () => {
        operation.generation = nextSettingsRead();
        report({ ...operation, kind: "reading" });
      }, () => {
        const latest = list();
        return online() && (!latest || latest.generation < operation.generation ||
          latest.items.find(item => item.setting_key === key)?.value === seen.value);
      })
    : await checkStoredValue(key, target, previous.warning);
  if (previous.kind === "conflict" && result.kind === "unknown") {
    result = { kind: "conflict" };
  }
  report({ ...operation, ...result });
  return result;
}

export function useSettingFields(offline: boolean) {
  const client = useQueryClient();
  const list = useSettings(offline);
  const { data: operations = {} } = useQuery<Operations>({
    queryKey: operationsKey, queryFn: skipToken, initialData: {}, gcTime: Infinity,
  });
  // A preflight may complete after navigation or even after a disconnect
  // and rapid reconnect. Only the initiating connection can send the PATCH.
  const connection = useRef({ online: false });
  useLayoutEffect(() => {
    const scope = { online: !offline };
    connection.current = scope;
    return () => { scope.online = false; };
  }, [offline]);
  const unavailable = list.isError || list.isPaused;
  return {
    offline, unavailable,
    loading: list.isLoading,
    locked: offline || unavailable || !list.data || list.isFetching,
    hasData: !!list.data,
    retry: list.refetch,
    field: (key: string) => fieldState(key, list.data, operations),
    run: (seen: HubSetting, edit?: Parameters<typeof runFieldOperation>[3]) => {
      const scope = connection.current;
      return runFieldOperation(client, seen, () => scope.online, edit);
    },
  };
}

export type SettingFields = ReturnType<typeof useSettingFields>;
