// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace OpenSmash.Core
{
    /// <summary>Persistent connection settings and launch/log helpers for the optional Windows yuzu room client. Passwords are never saved to disk.</summary>
    public sealed class YuzuRoomSettings
    {
        [JsonPropertyName("server")] public string Server { get; set; } = "";
        [JsonPropertyName("nickname")] public string Nickname { get; set; } = "OpenSmash";
        [JsonPropertyName("proxy_profile")] public string Profile { get; set; } = "eden";

        public const int DefaultPort = 24872;
        public static bool Supported => OperatingSystem.IsWindows();
        public bool ShouldAutoConnect => !string.IsNullOrWhiteSpace(Server);
        public static string ConfigPath(string repo) => Path.Combine(repo, "config", "yuzu_client.json");
        public static string LibDir(string repo) => Path.Combine(repo, "build", "yuzu");
        public static bool HasClientLibraries(string repo) =>
            File.Exists(Path.Combine(LibDir(repo), "enet.dll")) && File.Exists(Path.Combine(LibDir(repo), "libzstd.dll"));

        public static (string Host, string Port) SplitServer(string server)
        {
            string trimmed = (server ?? "").Trim().Replace('\uFF1A', ':');
            if (trimmed.Length == 0) return ("", "");
            int colon = trimmed.LastIndexOf(':');
            if (colon >= 0) return (trimmed[..colon].Trim(), trimmed[(colon + 1)..].Trim());
            return (trimmed, "");
        }

        public static string CombineServer(string host, string port)
        {
            string h = (host ?? "").Trim().Replace('\uFF1A', ':');
            string p = (port ?? "").Trim();
            if (h.Length == 0) return "";
            int colon = h.LastIndexOf(':');
            if (colon >= 0)
            {
                string embeddedPort = h[(colon + 1)..].Trim();
                h = h[..colon].Trim();
                if (h.Length == 0) return "";
                string effPort = p.Length > 0 ? p : embeddedPort;
                return effPort.Length > 0 ? $"{h}:{effPort}" : h;
            }
            return p.Length > 0 ? $"{h}:{p}" : h;
        }

        public static string ValidateHostAndPort(string host, string port, bool requireServer)
        {
            string h = (host ?? "").Trim().Replace('\uFF1A', ':');
            string p = (port ?? "").Trim();
            if (h.Length == 0)
            {
                if (requireServer) return "Enter a server address (hostname or IPv4).";
                if (p.Length > 0 && (!int.TryParse(p, out int emptyPort) || emptyPort < 1 || emptyPort > 65535))
                    return "The server port must be between 1 and 65535.";
                return null;
            }
            string combined = CombineServer(h, p);
            var (ch, cp) = SplitServer(combined);
            if (ch.Length == 0 || combined.Length >= 256 || !Regex.IsMatch(ch, @"\A[a-zA-Z0-9._-]+\z"))
                return "Enter a server hostname or IPv4 address.";
            if (cp.Length > 0 && (!int.TryParse(cp, out int parsed) || parsed < 1 || parsed > 65535 || !Regex.IsMatch(cp, @"\A[0-9]{1,5}\z")))
                return "The server port must be between 1 and 65535.";
            return null;
        }

        public static readonly string[] ClearedGameVariables =
        {
            "SSBU_NET_BACKEND", "SSBU_YUZU_SERVER", "SSBU_YUZU_PROXY_PROFILE", "SSBU_YUZU_PASSWORD", "SSBU_YUZU_TOKEN",
            "SSBU_YUZU_LIBDIR", "SSBU_YUZU_OPEN_PANEL", "SSBU_YUZU_DEFER_CONNECT",
            "SSBU_RB", "SSBU_RB_NET", "SSBU_RUNAHEAD", "SSBU_NET_HOST", "SSBU_NET_RELAY",
            "SSBU_NET_BIND", "SSBU_NET_ROOM", "SSBU_NET_NAME", "SSBU_NET_DIRECT", "SSBU_NET_PORT",
            "SSBU_DATA_ROOT", "SSBU_INPUT", "SSBU_ONLINE_TICKET_FILE"
        };

        public static YuzuRoomSettings Load(string repo)
        {
            string path = ConfigPath(repo);
            if (!File.Exists(path)) return new YuzuRoomSettings();
            var value = JsonSerializer.Deserialize<YuzuRoomSettings>(File.ReadAllText(path))
                ?? throw new InvalidDataException("The saved room settings are empty.");
            value.Server ??= "";
            value.Nickname ??= "OpenSmash";
            value.Profile = (value.Profile ?? "eden").ToLowerInvariant();
            return value;
        }

        public string Validate(string password = "") => Validate(password, requireServer: true);

        public string Validate(string password, bool requireServer)
        {
            string server = (Server ?? "").Trim();
            string nick = Nickname ?? "";
            string profile = (Profile ?? "").ToLowerInvariant();
            string pwd = password ?? "";
            if (server.Length > 0 || requireServer)
            {
                if (server.Length == 0 || server.Length >= 256 || !Regex.IsMatch(server, @"\A[a-zA-Z0-9._-]+(?::([0-9]{1,5}))?\z"))
                    return "Enter a server hostname or IPv4 address, optionally followed by :port.";
                int colon = server.LastIndexOf(':');
                if (colon >= 0 && (!int.TryParse(server[(colon + 1)..], out int port) || port < 1 || port > 65535))
                    return "The server port must be between 1 and 65535.";
            }
            if (!Regex.IsMatch(nick, @"\A[ a-zA-Z0-9._-]{4,20}\z"))
                return "Use 4–20 letters, digits, spaces, dots, underscores or hyphens for your nickname.";
            if (profile != "eden" && profile != "yuzu")
                return "Select a supported compatibility format.";
            if (pwd.Contains('\0') || Encoding.UTF8.GetByteCount(pwd) > 128)
                return "The password must fit in 128 UTF-8 bytes and contain no null characters.";
            return null;
        }

        public void Save(string repo, bool requireServer = true)
        {
            string error = Validate("", requireServer);
            if (error != null) throw new InvalidDataException(error);
            string path = ConfigPath(repo);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            var normalized = new YuzuRoomSettings
            {
                Server = (Server ?? "").Trim(),
                Nickname = Nickname,
                Profile = (Profile ?? "eden").ToLowerInvariant(),
            };
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temp, JsonSerializer.Serialize(normalized, new JsonSerializerOptions { WriteIndented = true }), new UTF8Encoding(false));
                File.Move(temp, path, true);
            }
            finally { if (File.Exists(temp)) File.Delete(temp); }
        }

        public Dictionary<string, string> BuildLaunchEnvironment(string password = "", bool? deferConnect = null)
        {
            bool defer = deferConnect ?? !ShouldAutoConnect;
            return BuildGameEnvironment(password, deferConnect: defer, openPanel: defer);
        }

        public Dictionary<string, string> BuildGameEnvironment(string password = "", bool deferConnect = false, bool openPanel = false)
        {
            string error = Validate(password, requireServer: !deferConnect);
            if (error != null) throw new InvalidDataException(error);
            string netLog = Environment.GetEnvironmentVariable("SSBU_NET_LOG");
            var env = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
            {
                ["SSBU_NET_BACKEND"] = "yuzu",
                ["SSBU_YUZU_SERVER"] = (Server ?? "").Trim(),
                ["SSBU_YUZU_PROXY_PROFILE"] = (Profile ?? "eden").ToLowerInvariant(),
                ["SSBU_NET_NAME"] = Nickname,
                ["SSBU_YUZU_PASSWORD"] = password ?? "",
                ["SSBU_RB"] = "0",
                ["SSBU_RUNAHEAD"] = "0",
                ["SSBU_NET_LOG"] = !string.IsNullOrEmpty(netLog) ? netLog : "1",
            };
            if (openPanel) env["SSBU_YUZU_OPEN_PANEL"] = "1";
            if (deferConnect) env["SSBU_YUZU_DEFER_CONNECT"] = "1";
            return env;
        }

        public static async Task<string> CheckGameExecutableAsync(string gameExe, CancellationToken cancel = default)
        {
            if (string.IsNullOrWhiteSpace(gameExe) || !File.Exists(gameExe))
                return "Build OpenSmash first.";
            var psi = new ProcessStartInfo(gameExe)
            {
                WorkingDirectory = Path.GetDirectoryName(gameExe) ?? Directory.GetCurrentDirectory(),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            psi.ArgumentList.Add("--yuzu-client-check");
            foreach (string key in psi.Environment.Keys.Where(k => k.StartsWith("SSBU_", StringComparison.OrdinalIgnoreCase) && !k.Equals("SSBU_CLANG", StringComparison.OrdinalIgnoreCase)).ToArray())
                psi.Environment.Remove(key);
            psi.Environment["SSBU_RB"] = "0";
            psi.Environment["SSBU_RUNAHEAD"] = "0";

            using var process = new Process { StartInfo = psi };
            try { if (!process.Start()) return "Could not inspect ssbu.exe."; }
            catch (Exception ex) { return "Could not inspect ssbu.exe: " + ex.Message; }

            using var linked = CancellationTokenSource.CreateLinkedTokenSource(cancel);
            linked.CancelAfter(TimeSpan.FromSeconds(15));
            using var reg = linked.Token.Register(() => { try { if (!process.HasExited) process.Kill(true); } catch { } });
            try
            {
                Task<string> outTask = process.StandardOutput.ReadToEndAsync(linked.Token);
                Task<string> errTask = process.StandardError.ReadToEndAsync(linked.Token);
                await process.WaitForExitAsync(linked.Token);
                string stdout = await outTask;
                await errTask;
                bool ok = process.ExitCode == 0 && stdout.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                    .Any(line => line.Trim() == "yuzu-room-client protocol=1");
                return ok ? null : "This ssbu.exe has no yuzu client. Rebuild the game runtime first.";
            }
            catch (OperationCanceledException) when (!cancel.IsCancellationRequested)
            {
                return "Checking ssbu.exe timed out.";
            }
        }

        public static string ConnectionError(string line)
        {
            const string prefix = "[yuzu] ";
            if (string.IsNullOrEmpty(line) || !line.StartsWith(prefix, StringComparison.Ordinal)) return null;
            string message = line[prefix.Length..];
            if (message.StartsWith("state: ", StringComparison.Ordinal)) message = message[7..];
            if (message.StartsWith("nickname is invalid or already in use", StringComparison.Ordinal))
                return "The room rejected this nickname (invalid or already in use). Close the game if it is open, choose another nickname, and reconnect.";
            if (message.StartsWith("wrong room password", StringComparison.Ordinal))
                return "The room rejected the password. Close the game if it is open, correct the password, and reconnect.";
            if (message.StartsWith("room is full", StringComparison.Ordinal))
                return "The room is full. Try again when a place is available.";
            if (message.StartsWith("room protocol version differs", StringComparison.Ordinal))
                return "The room uses an unsupported protocol version.";
            foreach (string reason in new[] { "room closed", "removed by room host", "banned from room", "virtual IP is in use", "missing client libraries", "incompatible client library", "unsupported or malformed room information format" })
                if (message.StartsWith(reason, StringComparison.Ordinal)) return "Room connection failed: " + message;
            return null;
        }

        public static string RoomStatus(string line)
        {
            if (ConnectionError(line) is string error) return error;
            if (!string.IsNullOrEmpty(line) && line.StartsWith("[yuzu] state: ", StringComparison.Ordinal))
            {
                string state = line[14..];
                if (state == "connected") return "Connected to room. In the game, open Local Wireless to host or join a match.";
                if (state == "connecting") return "Connecting to the room server…";
                if (state == "waiting for room admission") return "Connected to server. Waiting for room admission…";
                return "Room connection: " + state;
            }
            if (!string.IsNullOrEmpty(line) && line.StartsWith("[yuzu] joined ", StringComparison.Ordinal))
                return "Connected to room. In the game, open Local Wireless to host or join a match.";
            if (!string.IsNullOrEmpty(line) && (line.StartsWith("[yuzu] connection lost", StringComparison.Ordinal) || line.StartsWith("[yuzu] room handshake timed out", StringComparison.Ordinal)))
                return "Connection lost or timed out. The client is retrying.";
            return null;
        }

        public static string LogError(string logPath)
        {
            try
            {
                using var file = new FileStream(logPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                byte[] bytes = new byte[65536];
                int first = file.Read(bytes, 0, bytes.Length);
                string text = Encoding.UTF8.GetString(bytes, 0, first);
                if (file.Length > bytes.Length)
                {
                    file.Seek(Math.Max(first, file.Length - bytes.Length), SeekOrigin.Begin);
                    int last = file.Read(bytes, 0, bytes.Length);
                    text += "\n" + Encoding.UTF8.GetString(bytes, 0, last);
                }
                foreach (string line in Enumerable.Reverse(text.Split('\n')))
                    if (ConnectionError(line.TrimEnd('\r')) is string reason) return reason;
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return null;
        }

        public static string EarlyExitMessage(string logPath) =>
            LogError(logPath) ?? "The game closed before startup completed. Open the log for details, then try again.";
    }
}
