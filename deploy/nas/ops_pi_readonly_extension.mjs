// Nyx ops-pi 唯讀白名單 Extension（Debian 13 NAS 宿主機用）
// 規則：
// 1. 拔除所有寫檔工具（write / edit / patch），確保 ops-pi 僅能唯讀診斷。
// 2. bash / shell 指令僅放行嚴格唯讀白名單，禁止任意腳本、管線寫入與讀取 .env.secrets。

export const READONLY_COMMAND_PREFIXES = [
  "zfs list",
  "zpool status",
  "docker stats",
  "docker ps",
  "docker logs",
  "ip route",
  "ip addr",
  "ip a",
  "ping",
  "getent",
  "dig",
  "nslookup",
  "ss",
  "curl -I",
  "curl -sI",
  "cat /etc/resolv.conf",
  "cat /proc/meminfo",
  "cat /proc/loadavg",
  "journalctl",
  "df",
  "free",
  "uptime",
  "nproc",
  "lscpu",
  "lsblk",
  "uname",
  "date",
  "hostname",
  "ps",
];

export const FORBIDDEN_COMMAND_PATTERNS = [
  /\.env\.secrets/i,
  /docker\s+(?:compose\s+)?(?:up|down|restart|stop|rm|pull|exec|run)/i,
  /\b(?:rm|mv|cp|chmod|chown|sudo|su|zfs\s+destroy|systemctl\s+(?:start|stop|restart))\b/i,
  /[>;`]|&&|\|\|/,
];

export function isReadonlyCommandAllowed(command) {
  const cleaned = String(command || "").trim();
  if (!cleaned) return false;
  for (const pattern of FORBIDDEN_COMMAND_PATTERNS) {
    if (pattern.test(cleaned)) return false;
  }
  return READONLY_COMMAND_PREFIXES.some(
    (prefix) => cleaned === prefix || cleaned.startsWith(`${prefix} `)
  );
}

export default function opsPiReadonlyExtension(pi) {
  // 拔除寫檔工具，若執行期試圖呼叫則立即拒絕
  pi.on("tool_call", async (event) => {
    const toolName = String(event?.toolName || "").toLowerCase();
    if (toolName === "write" || toolName === "edit" || toolName === "patch") {
      return {
        block: true,
        reason: "ops-pi 為唯讀維運引擎，禁止執行寫檔工具；如需修改請回傳 escalate: true 交由 AGY CLI 產出 git diff 提案。",
      };
    }
    if (toolName === "bash" || toolName === "shell") {
      const cmd = event?.input?.command || "";
      if (!isReadonlyCommandAllowed(cmd)) {
        return {
          block: true,
          reason: `指令未在 ops-pi 唯讀白名單內（禁止執行）：${String(cmd).slice(0, 120)}`,
        };
      }
    }
    return undefined;
  });
}
