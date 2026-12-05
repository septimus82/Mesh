# LAN testing (Online Step 2): two computers, one private network

Mesh's multiplayer server listens on loopback (127.0.0.1) unless it is told otherwise. `--lan ADDRESS` is an opt-in
test mode for two computers on one **trusted private network** (your own home or office LAN). It is not an online
service, and it is not safe on any network you don't control.

## What LAN mode does, and what it does not

- **One address.** `python -m mesh_net.server --lan ADDRESS[/PREFIX]` binds exactly one private IPv4 address of this
  machine (10/8, 172.16/12, 192.168/16, or 169.254/16 link-local). It refuses, naming the reason: a wildcard
  (`0.0.0.0`, `::`, an empty address), loopback, a public address, any IPv6 address (an IPv4-mapped one such as
  `::ffff:0.0.0.0` too), a hostname, and an address this machine doesn't have. No environment variable or config key
  turns LAN mode on: only the flag does. Every Mesh listener refuses at bind time anything other than 127.0.0.1 or
  a private address, however the server was set up.
- **Peers from the subnet only.** Connections from outside the address's subnet are cut before they are read. The
  subnet is /24 unless you give a prefix (`--lan 10.0.0.5/16`). The server prints a refusal naming the subnet. (The
  plan said "loopback and same subnet". A LAN server binds only its LAN address, so loopback can't reach it anyway,
  and the filter accepts the subnet only: it fails closed. PC A's own client connects to PC A's LAN address, which
  is inside the subnet.)
- **A join secret per run.** At start the server makes a fresh random join secret, writes it to a new file, and
  prints the file's **path** (never the secret). Every join must carry it, in every mode (`--expedition`,
  `--project`, `--coop`). A join without it, or with a wrong one (including the previous run's), is refused with
  the code `join_secret`. The server logs "missing" or "wrong", never what was sent. The file is deleted when the
  server stops (Ctrl+C, or Ctrl+Break on Windows).
- **Disposable characters only.** With `--store`, LAN mode serves only a store made with
  `python -m mesh_net.characters new-store PATH --disposable`. Any other store is refused, so your real character
  stores can never be served on a network.
- **The join secret is an admission gate, not secure authentication.** It keeps a stray client on the same network
  from wandering in. It does not stop someone who can watch the network.
- **Unencrypted.** Nothing is encrypted. Character keys, the join secret and all play cross the network in clear,
  and anyone on the network can read them. So use disposable test values only, and delete them afterwards (the
  tool does this for you on PC A; delete PC B's copy yourself).

Without `--lan`, nothing changes: same bind (127.0.0.1), same banner, same wire.

## Install Mesh on PC B

Use the same Mesh version on both computers (the wire version is checked exactly). Either:

- **a checkout:** clone the repository, check out the same commit as PC A, then run
  `python -m pip install -e ".[dev]"` in a virtual environment (Python 3.11 or later); or
- **the wheel:** copy the wheel built from the same commit and run `python -m pip install <wheel>` in a virtual
  environment.

For `--project`, PC B also needs its own copy of the same project.

## Windows firewall (PC A)

Only PC A (the server) needs to accept inbound connections. Allow only Python's inbound TCP on the chosen port,
from the local subnet, on the **Private** profile only.

1. Check the network is marked Private (in an elevated PowerShell):

   ```powershell
   Get-NetConnectionProfile
   ```

   `NetworkCategory` must be `Private`. If it says `Public`, stop: either it is a public or guest network (don't
   test there), or it is your own network and you set it to Private in Settings > Network & internet first.

2. Find the interpreter that will actually listen. The tool runs the server with the Python you start it with; in
   a virtual environment the base interpreter is the one that listens:

   ```powershell
   py -3.13 -c "import sys; print(sys._base_executable)"
   ```

3. Add the rule (elevated PowerShell; put the path step 2 printed after `-Program`):

   ```powershell
   New-NetFirewallRule -DisplayName "Mesh LAN test" -Direction Inbound -Action Allow -Profile Private `
     -Program "C:\path\printed\by\step2\python.exe" -Protocol TCP -LocalPort 46870 -RemoteAddress LocalSubnet
   ```

4. If Windows still shows its "allow access" dialog when the server starts, tick **Private networks** only, never
   Public. (That dialog makes its own rules for `python.exe`; see step 5.)

5. **Remove the rule when the test is done:**

   ```powershell
   Remove-NetFirewallRule -DisplayName "Mesh LAN test"
   Get-NetFirewallRule -Direction Inbound | Where-Object DisplayName -like "*python*" | Format-Table DisplayName, Profile, Enabled
   ```

   The second command lists any rules the Windows dialog made for Python. Remove the ones made for this test with
   `Remove-NetFirewallRule -DisplayName "<the name it shows>"`.

Never add the rule on the Public profile. Never test on a public, guest, hotel, school or café network. Don't set
up port forwarding, and don't change the router: both computers must be on the same local network.

## The test (PC A runs the tool)

On PC A, in a checkout (find PC A's private address with `ipconfig`, "IPv4 Address"):

```powershell
py -3.13 tooling/net_lan_check.py --lan 192.168.1.20 --report D:\lan_report.md --idle-seconds 60
```

The report's folder must exist, and the report must not (both are checked before anything starts). The tool makes
a new temp folder (`%TEMP%\mesh-lan-check-*`) with a fresh disposable character store and two key files, starts the
server with `--lan` and `--metrics`, and prints:

- a folder to copy to PC B (USB stick or similar): B's key file and a copy of the join secret file;
- the exact client command for PC B (`<FOLDER>` is where you copied that folder), and the one for PC A.

The windows are yours to play. The tool never presses keys or clicks for you. Whatever happens (Ctrl+C while it
starts, a failure, an error), it ends the server it started.

`--project D:\copy\of\project --scene ROOM` runs the test on one room of a project copy instead of the packaged
expedition. That mode has no accounts and no characters, so the join secret is the only gate.

### Phases

The first `--idle-seconds` (default 60) are the **idle** phase: leave the clients unconnected, or connected and
standing still. After that it is the **active** phase: move. Press Enter in the tool's console to switch phase again
(for example, idle with both players standing still). Each second of measurement belongs to exactly one phase: the
one in force at the middle of that second.

### Steps

1. PC A and PC B each start their client. Both join the one room, each moves, and each sees the other move where
   it is.
2. **Network drop:** turn off PC B's network (Wi-Fi off, or unplug it) for about 10 s, then turn it back on. In PC
   B's window press **R** (resume). PC A is unaffected.
3. **Client restart:** close PC B's client (or kill it), then start it again with the same command.
4. **Negative checks:**
   - start a client without `--join-secret`: it is refused (`join_secret`);
   - start one with a wrong secret file, or the file from an earlier run: refused;
   - start one with `--server 8.8.8.8`: the client refuses to start (not a private address).
5. Stop with **Ctrl+C** in the tool's console, or let `--minutes N` run out. The tool stops the server, writes the
   report, and deletes its temp folder (the disposable store, both key files and the copy of the secret). The
   server deletes its own secret file.
6. On PC B, delete the folder you copied there (its key file and the copy of the join secret).
7. Remove the firewall rule (above).

### Acceptance checklists

The report prints only the checklist of the mode that was run.

**Expedition mode** (disposable persistent characters):

- both joined, each with its own disposable character; each moved; each saw the other where it was;
- after the network drop and R: back as **the same character in the same room** (the report's reconnect table: same
  player, same room);
- after the client restart with the same key file: back as the same character;
- the server kept running; the negative checks refused; the firewall rule and PC B's copy removed.

**Project-room mode** (no accounts, no persistent character):

- both joined the one shared room; each moved; positions agree;
- after the network drop: PC B rejoined the room (R, or N as a new player); PC A unaffected;
- after the client restart: PC B joined again **as a new player** (nothing persistent is checked in this mode);
- the server kept running; the negative checks refused; the firewall rule and PC B's copy removed.

## The report

The report is a Markdown file at `--report`. It contains:

- **Whole run**, from the server's summary, exact: tick duration (the room's step plus send) p50, p95 and max;
  overruns (ticks whose step plus send took longer than one tick, 50 ms); `stalled` (seconds the tick loop was held
  up); process CPU %; peak memory; payload bytes in and out in total and per player per second; and the most
  players at once.
- **Idle and active phases**, each on its own: tick p50 and p95 are **approximations** (the median of the seconds'
  p50s, and the worst second's p95), shown beside the exact whole-run figures. Max, overruns, CPU %, peak memory,
  payload bytes per player per second and stalled time are exact over the phase's seconds.
- **Sessions seen**: joins, resumes, leaves, and refusals with their reason (a peer from outside the subnet, a
  missing or wrong join secret).
- **Disconnects and reconnects**, with times. In expedition mode: whether that player came back, after how long,
  and in which room (a character keeps its player number while it is retained, so the same number back is the same
  character). In project-room mode: the next join, which is a new player.
- **The checklist** of the mode that was run, for you to tick.

**Bytes are application payload**: the frames the server wrote and read. They are not network bandwidth: TCP/IP
headers, ACKs and retransmissions are not counted. To measure the network itself, use Windows Resource Monitor
(Network tab, the `python.exe` process), or compare `Get-NetAdapterStatistics` before and after the test.

Player-seconds are exact: each player counts from its join to its leave, and the last, partial second at shutdown
is measured too.

The report never contains the join secret, a key, or key-file contents. If it can't be written, the run's metrics
are kept beside it (`<report name>.metrics.jsonl`), never thrown away.

## After an abnormal end

If the tool or the server was killed (the window closed, the PC crashed, Task Manager), these may remain:

| What | Where | Holds |
|---|---|---|
| `mesh-lan-check-*` folder | `%TEMP%` on PC A (`$env:TEMP`) | the disposable store `characters.db`, key files `a.json`, `for_pc_b\b.json`, `for_pc_b\join_secret.txt`, `metrics.jsonl`, `server.log` |
| `mesh-join-secret-*.txt` | `%TEMP%` on PC A | the server's join secret file |
| `<report name>.metrics.jsonl` | beside the report | the run's metrics only (no secret, no key) |
| the copied folder | wherever you put it on PC B | B's key file and the copy of the join secret |

Find and delete them (PowerShell on PC A):

```powershell
Get-ChildItem $env:TEMP -Filter "mesh-lan-check-*" -Directory
Get-ChildItem $env:TEMP -Filter "mesh-join-secret-*.txt"
Get-ChildItem $env:TEMP -Filter "mesh-lan-check-*" -Directory | Remove-Item -Recurse -Force
Get-ChildItem $env:TEMP -Filter "mesh-join-secret-*.txt" | Remove-Item -Force
```

Check that no server is still listening (use your port), and end it if one is:

```powershell
Get-NetTCPConnection -LocalPort 46870 -State Listen
Get-NetTCPConnection -LocalPort 46870 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess }
```

On PC B, delete the copied folder. Then remove the firewall rule (above).

## `--metrics FILE` on its own

Any server run (loopback too) can measure itself: `python -m mesh_net.server ... --metrics FILE` appends one JSON
line a second (`tick_ms` p50/p95/max, `overruns`, `cpu_percent`, `memory_bytes`, `memory_peak_bytes`, payload
`bytes_in` and `bytes_out`, `players` with each player's payload bytes in and out, `player_count`, `player_seconds`,
`stalled`, `wall`), an event line for each join, leave and refusal, a last line for the partial second, and a
`summary` line when it stops (Ctrl+C, or Ctrl+Break on Windows). Without the flag nothing is measured.

The last line is marked `"partial": true`. It covers only the time since the line before it, so it may hold no tick
at all (`ticks` 0), but it still carries the bytes and player-seconds of that time, so the lines add up exactly to
the summary. When it is shorter than 0.1 s its `cpu_percent` is `null`: the OS's CPU clock moves in steps (15.6 ms
on Windows) too coarse to give a percentage over a few milliseconds. The tool's report leaves a null CPU figure and a
zero-tick line's empty tick spread out of the phase figures.

## Limits

IPv4 only, at most 8 players, one trusted private network, no encryption, no accounts or sign-up, no internet
exposure. On Linux, "an address of this machine" is read from the machine's own name (`getaddrinfo(hostname)`). If
your address isn't listed there, the server refuses it.
