# LAN testing (Online Step 2): two computers, one private network

Mesh's multiplayer server listens on loopback (127.0.0.1) unless it is told otherwise. `--lan ADDRESS` is an opt-in
test mode for two computers on one **trusted private network** (your own home or office LAN). It is not an online
service, and it is not safe on any network you don't control.

## What LAN mode does, and what it does not

- **One address.** `python -m mesh_net.server --lan ADDRESS[/PREFIX]` binds exactly one private IPv4 address of this
  machine (10/8, 172.16/12, 192.168/16, or 169.254/16 link-local). It refuses, naming the reason: a wildcard
  (`0.0.0.0`, `::`, an empty address), loopback, a public address, any IPv6 address, a hostname, and an address this
  machine doesn't have. No environment variable or config key turns LAN mode on: only the flag does.
- **Peers from the subnet only.** Connections from outside the address's subnet are cut before they are read. The
  subnet is /24 unless you give a prefix (`--lan 10.0.0.5/16`). The server prints a refusal naming the subnet.
- **A join secret per run.** At start the server makes a fresh random join secret, writes it to a new file, and
  prints the file's **path** (never the secret). Every join must carry it, in every mode (`--expedition`,
  `--project`, `--coop`). A join without it, or with a wrong one (including the previous run's), is refused with
  the code `join_secret`. The server logs "missing" or "wrong", never what was sent. The file is deleted when the
  server stops.
- **Disposable characters only.** With `--store`, LAN mode serves only a store made with
  `python -m mesh_net.characters new-store PATH --disposable`. Any other store is refused, so your real character
  stores can never be served on a network.
- **The join secret is an admission gate, not secure authentication.** It keeps a stray client on the same network
  from wandering in. It does not stop someone who can watch the network.
- **Unencrypted.** Nothing is encrypted. Character keys, the join secret and all play cross the network in clear,
  and anyone on the network can read them. So use disposable test values only, and delete them afterwards (the
  tool does this for you).

Without `--lan`, nothing changes: same bind (127.0.0.1), same banner, same wire.

## Install Mesh on PC B

Use the same Mesh version on both computers (the wire version is checked exactly). Either:

- **a checkout:** clone the repository, check out the same commit as PC A, then run
  `python -m pip install -e ".[dev]"` in a virtual environment (Python 3.11 or later); or
- **the wheel:** copy the wheel built from the same commit and run `python -m pip install <wheel>` in a virtual
  environment.

For `--project`, PC B also needs its own copy of the same project.

## Windows firewall (PC A)

Only PC A (the server) needs to accept inbound connections. Allow only Python's inbound TCP on the chosen port, on
the **Private** profile only.

1. Check the network is marked Private (in an elevated PowerShell):

   ```powershell
   Get-NetConnectionProfile
   ```

   `NetworkCategory` must be `Private`. If it says `Public`, stop: either it is a public or guest network (don't
   test there), or it is your own network and you set it to Private in Settings > Network & internet first.

2. Add the rule (elevated PowerShell; use the `python.exe` you run the server with,
   `python -c "import sys; print(sys.executable)"` prints it):

   ```powershell
   New-NetFirewallRule -DisplayName "Mesh LAN test" -Direction Inbound -Action Allow -Profile Private `
     -Program "C:\path\to\python.exe" -Protocol TCP -LocalPort 46870
   ```

3. If Windows still shows its "allow access" dialog when the server starts, tick **Private networks** only, never
   Public. (That dialog makes its own rules for `python.exe`; see step 4.)

4. **Remove the rule when the test is done:**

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

The tool makes a new temp folder with a fresh disposable character store and two key files, starts the server with
`--lan` and `--metrics`, and prints:

- a folder to copy to PC B (USB stick or similar): B's key file and a copy of the join secret file;
- the exact client command for PC B (`<FOLDER>` is where you copied that folder), and the one for PC A.

The windows are yours to play. The tool never presses keys or clicks for you.

`--project D:\copy\of\project --scene ROOM` runs the same test on one room of a project copy instead of the
packaged expedition. There are no characters in that mode, so the join secret is the only gate.

### Phases

The first `--idle-seconds` (default 60) are the **idle** phase: leave the clients unconnected, or connected and
standing still. After that it is the **active** phase: move. Press Enter in the tool's console to switch phase again
(for example, idle with both players standing still). The report gives the measurements of each phase separately.

### Steps

1. PC A and PC B each start their client. Both join the one room, each moves, and each sees the other move where
   it is.
2. **Network drop:** turn off PC B's network (Wi-Fi off, or unplug it) for about 10 s, then turn it back on. In PC
   B's window press **R** (resume). B is back as the same character in the same room. PC A is unaffected.
3. **Client restart:** close PC B's client (or kill it), then start it again with the same command and key file. B
   is back as the same character.
4. **Negative checks:**
   - start a client without `--join-secret`: it is refused (`join_secret`);
   - start one with a wrong secret file, or the file from an earlier run: refused;
   - start one with `--server 8.8.8.8`: the client refuses to start (not a private address).
5. Stop with **Ctrl+C** in the tool's console, or let `--minutes N` run out. The tool stops the server, writes the
   report, and deletes its temp folder (the disposable store, both key files and the copy of the secret). Delete the
   folder you copied to PC B too.
6. Remove the firewall rule (above).

## The report

The report is a Markdown file at `--report`. It contains:

- **Whole run**, from the server's summary: tick duration (the room's step plus send) p50, p95 and max; overruns
  (ticks whose step plus send took longer than one tick, 50 ms); `stalled` (seconds the tick loop was held up);
  process CPU %; peak memory; bytes in and out in total and per player per second; and the most players at once.
- **Idle and active phases**, each measured on its own: tick p50 (median of the seconds' p50s), worst p95, max,
  overruns, CPU %, peak memory, bytes per player per second in and out, and stalled time.
- **Sessions seen**: joins, resumes, leaves, and refusals with their reason (a peer from outside the subnet, a
  missing or wrong join secret).
- **Disconnects and reconnects**: each leave, with its time, and whether that player came back, after how long,
  and in which room. In the expedition world a character keeps its player number while it is retained, so the same
  number coming back is the same character.
- **A checklist** of the steps above for you to tick.

The report never contains the join secret, a key, or key-file contents.

## `--metrics FILE` on its own

Any server run (loopback too) can measure itself: `python -m mesh_net.server ... --metrics FILE` appends one JSON
line a second (`tick_ms` p50/p95/max, `overruns`, `cpu_percent`, `memory_bytes`, `memory_peak_bytes`, `bytes_in`,
`bytes_out`, `players` with each player's bytes in and out, `player_count`, `stalled`, `wall`), an event line for each
join, leave and refusal, and a `summary` line when it stops (Ctrl+C, or Ctrl+Break on Windows). Without the flag
nothing is measured.

## Limits

IPv4 only, at most 8 players, one trusted private network, no encryption, no accounts or sign-up, no internet
exposure. On Linux, "an address of this machine" is read from the machine's own name (`getaddrinfo(hostname)`). If
your address isn't listed there, the server refuses it.
