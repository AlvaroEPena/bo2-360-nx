# Unattended Windows build

A launcher can build and start the Windows game with no mouse and no keyboard. One command takes the folder with the
player's game files, fetches every tool the PC lacks into the tools folder, builds, and writes a result file that
says where the programs are and how to start them.

The kit's interactive files (`Build bo2-360-nx.bat`, `Extract game files.bat`) work as before. This page describes
the second way in.

**Status: run on one PC on 2026-12-20.** Windows 11 Pro, Ryzen 7 9700X (8 cores, 16 threads), 64 GB of memory, an
SSD, a GeForce RTX 5080, a disc image of the game and Title Update 18, no DLC. The command ran with
`--accept-msvc-license --portable-only`, so every tool and Microsoft's files came from the downloads, and the
installed Visual Studio was left alone: the build's dependency records name only headers from the tools folder. All
three modes built from empty folders in one run with exit code 0, and each program started in a window, opened its
Vulkan renderer and ran for 60 seconds with no error in its log. The numbers on this page come from that PC.
Untested: a PC with no Visual Studio at all, a controller, full screen, saves, DLC, `--msvc-method installer`, a
whole build with the Python that `Unattended build.cmd` downloads (the PC had Python 3.12; see below), and a slow
connection.

A second round on the same PC on 2026-12-20, with Zombies alone, checked the reuse of a work folder by a changed
kit, a tools folder behind a junction, the place of the downloaded Python, and cancelling. The sections "A work
folder and a newer kit", "Cancelling a build" and "The tools it fetches" hold what was run and what is untested.
The download of Python was run with a `PATH` that held no Python: `Unattended build.cmd` fetched Python 3.14.11 into
the folder named with `--tools` (given once as `--tools "<folder with a space>"` and once as `--tools=<folder>`),
started `unattended.py` with it, and the run ended as expected with exit code 10 at the game-files check. The kit's
folder held no `tools` folder and no `__pycache__` folder after all the runs of that round.

## The command

```
"Unattended build.cmd" --game-files "D:\dumps\Black Ops II"
```

`Unattended build.cmd` is at the kit's root, beside `Build bo2-360-nx.bat`. It finds a Python 3.11 or later; when
none is installed it downloads Python's embeddable package from python.org into the tools folder (`--tools`, or
`tools` in the kit when the option is absent), as `<tools>\python-<version>`, checks its SHA-256, and uses that. Then
it runs `unattended.py`, which runs `source/tools/install/unattended_build.py`. A launcher that has its own Python
can run `unattended.py` directly with the same options.

With `--tools`, `--work` and `--out` set to folders outside the kit, the kit's folder stays as it was unpacked:
every download goes to the tools folder, and the command file sets `PYTHONDONTWRITEBYTECODE`, so Python leaves no
`__pycache__` folders in it. One kit folder and one tools folder can then serve several builds.

It reads no input. Standard input is the null device for it and for every tool it starts. It opens no window of its
own. A launcher that starts it hidden should start it with a hidden console (`CREATE_NO_WINDOW`), which the tools it
starts then share.

| Option | Meaning |
|---|---|
| `--game-files FOLDER` | A folder with the game (the Xbox 360 disc image or the folder extracted from it), Title Update 18 and the DLC, in any layout. Repeat it for several folders. Default: `Game Files` in the kit. |
| `--out FOLDER` | Where the finished game goes: `<out>\windows\bo2zm`. Default: `build` in the kit. |
| `--work FOLDER` | Where the build works. The path must have no spaces. Default: `work` in the kit. A path with spaces is replaced by its Windows short name; when Windows has none, the run ends with exit code 2. The build never picks a folder at the root of a drive. |
| `--modes M` | `zm` (Zombies), `mp` (Multiplayer), `cp` (Campaign), comma-separated. Default: `zm,mp,cp`, the whole game. |
| `--tools FOLDER` | Where fetched tools are kept, the fallback Python included. Default: `tools` in the kit. A second run finds them there and downloads nothing. |
| `--skip-bootstrap` | Download nothing. Use the tools that are installed or already in the tools folder. |
| `--result FILE` | Also write the result here. A failed run writes its error here too. A wrong command line (exit code 2) ends before the file is written. |
| `--progress-file FILE` | Also write the newest progress here as JSON. See "What it prints". |
| `--cancel-file FILE` | End the run when this file appears. See "Cancelling a build". |
| `--accept-msvc-license` | You accept [Microsoft's licence for Visual Studio Build Tools](https://go.microsoft.com/fwlink/?LinkId=2179911). When no Visual Studio with the C++ tools and no Windows SDK is installed, Microsoft's compiler libraries and Windows SDK are fetched from Microsoft. Without this option such a PC ends with exit code 20, and the message gives the licence's address. |
| `--msvc-method packages\|installer` | How Microsoft's files are fetched. `packages` (default): into the tools folder, without administrator rights. `installer`: Microsoft's Build Tools installer; Windows asks once for an administrator's consent. |
| `--portable-only` | Fetch the pinned tools and Microsoft's files even when the PC has its own. An installed Visual Studio is left alone; Microsoft's files then need `--accept-msvc-license`. |
| `--allow-unverified` | Accept a tool download whose pin has no SHA-256. Every pin has one today. |
| `--keep-downloads` | Keep the downloaded archives after unpacking. |
| `--ignore-disk-space` | Build even when the free-space estimate says there is too little room. |
| `--no-dlc`, `--jobs N`, `--no-lto`, `--low-memory`, `--redo STEP` | As in `bo2zm_install.py`. |

Running the same command again carries on where the last run stopped: finished build steps and unpacked tools are
kept. A run with other modes keeps the tools and the source copy and runs the game-file, code and shader steps
again. A kit whose scripts or source changed runs every build step again; see "A work folder and a newer kit".

`--out`, `--work` and `--tools` are used by their real paths. A junction, a symbolic link or a short name on the way
is resolved first, and every printed line then shows the resolved path. A folder on a mapped network drive keeps
its drive letter.

A wrapper written as a `.cmd` file passes the options on with `%*`. cmd splits numbered arguments (`%1`) at commas,
so `--modes zm,mp,cp` arrives broken that way.

## What it prints

One line for each stage, then the build's own progress, then one result line:

```
>> stage 1/6 game-files: looking for the game, Title Update 18 and the DLC in D:\dumps\Black Ops II
>> stage 2/6 tools: fetching the missing tools into D:\kit\tools
>> stage 3/6 check: checking the tools
>> stage 4/6 disk-space: checking the free disk space
>> stage 5/6 build: building zm, mp, cp for Windows in D:\kit\work
>> stage 6/6 manifest: writing D:\kit\build\recomp.json
>> result: ok D:\kit\build\recomp.json
```

A failed run ends with `>> result: error <code> <name>: <message>`. The game files are checked first, so a wrong
dump fails before anything is downloaded.

### Progress

Between those lines the run prints one more kind of line for a launcher's progress bar:

```
>> progress 14 build -
>> progress 16 build codegen
>> progress 26 build shaders
>> progress 45 build shaders
>> progress 59 build build-windows
>> progress 100 manifest -
```

The form is `>> progress <percent> <stage> <step>`, which the pattern `^>> progress (\d+) (\S+) (\S+)$` reads.

- `<percent>` is a whole number from 0 to 100 for the whole run. It never goes back, and 100 comes only with a
  finished game, on the line before `>> result: ok`.
- `<stage>` is the name from the newest `>> stage` line.
- `<step>` is the build step inside stage `build`: `source`, `game`, `decrypt`, `codegen`, `codegen-campaign`,
  `shaders`, `shaders-campaign`, `icons`, `build-windows`, `build-windows-campaign`, `layout-windows`. Other stages
  have `-`.
- A line comes each time the percentage, the stage or the step changes: about 50 lines for Zombies alone and 60
  for all three modes.

The percentage is an estimate. Each stage has a fixed share (the tools 10 points, the build 85), each build step
counts with the time it took on the PC measured, and inside a step the build's own counters move it: the megabytes
downloaded, the shaders compiled, Ninja's `[n/total]`. A step that was finished by an earlier run passes at once. On
a slower PC the bar moves at another speed and keeps its order. Measured on a Zombies build of 5 min 45 s with the
tools already fetched: 49 lines, and the percentage stayed within 6 points of the share of time that had passed.

`--progress-file FILE` writes the same to a file, replaced as a whole each time, for a launcher that polls:

```json
{"schema_version": 1, "state": "running", "percent": 45, "stage": "build", "step": "shaders"}
```

`state` is `running`, then `ok` or `error` when the run ends. The lines that start with `>> stage` and `>> result`
and the build's own lines are the same as before.

## Exit codes

| Code | Name in the result file | Meaning |
|---|---|---|
| 0 | `ok` | The game is built and `recomp.json` is written. |
| 1 | `unexpected-error` | An error the kit did not foresee. The message says what. |
| 2 | `usage` | The command line is wrong, or the work folder's path has spaces. |
| 10 | `game-files-missing` | A game files folder does not exist, or the game was not found in it. |
| 11 | `wrong-game-files` | The game files are not the ones this port is built from: a checksum differs. |
| 12 | `title-update-missing` | Title Update 18 was not found. |
| 20 | `tool-missing` | A tool is missing and was not fetched. The message names each one. Microsoft's files without `--accept-msvc-license` end here. |
| 21 | `tool-download-failed` | A tool could not be downloaded, its download failed the checksum, or the checked download could not be unpacked. An unpack failure's message starts with `unpacking failed` and, for Microsoft's SDK, names msiexec's exit code. |
| 30 | `build-failed` | A build step failed. The message names the step and its log file in `<work>\logs`. |
| 40 | `disk-space` | There is not enough free disk space. |
| 50 | `cancelled` | The file named with `--cancel-file` appeared, and the run ended itself and its tools. |
| 51 | `work-folder-in-use` | Another build is running in the work folder. The message names its process id. |

## A work folder and a newer kit

The build works in a copy of the kit's source tree, `<work>\src`. A launcher can keep one work folder across kit
versions: the first build step brings the copy in line with the kit it is run from.

- The step runs whenever the kit's source files or host tools changed (one checksum over the contents of every
  source file and the sizes of the host tools), and every later step runs again after it.
- A file the copy lacks is added as a copy, about 400 MB in all. The build steps write into the work folder, and
  the kit's own files stay as they were unpacked.
- A file whose content differs from the kit's is replaced. Two files count as equal when their sizes and their
  SHA-256 match. A hard link, as the 1.1.0-unattended.1 kit made, is replaced by a copy. The replacement is a copy with the current time,
  so Ninja compiles it again even when the kit's file is older than the last build.
- A file the kit no longer has is removed, when an earlier run of this step put it there. `<work>\kit.json` holds
  that list. Everything else in the copy stays: the generated code (`app\generated`, `campaign\generated`), the
  build folders (`app\out`, `campaign\out`, `sdk\out`), the decrypted programs (`work`) and the logs belong to
  later steps.
- `<work>\kit.json` also records the kit: its name (from `kit.json` at the kit's root), the version of the game's
  project and the checksum. When they differ from the kit in use, the step prints `the kit changed: this work folder
  was made from <name> <version> <checksum>`, then `kit: <name> <version> <checksum>` and `<n> files: <a> added, <r>
  replaced, <d> removed`.
- A work folder made by a kit older than this record has no list. Its changed files are replaced all the same;
  files the newer kit dropped stay that one time, and the step says so.

Checked on 2026-12-20 with a finished Zombies build, the kit and the work folder on one drive:

- The same command again, nothing changed: 3 s, every step `done earlier`.
- Then `sdk/src/system/xsocket.cpp` in the kit was replaced by a file with one changed log text and a modification
  time in 2020, and `README.md` was taken out of the kit. The next run printed `the kit changed`, then `20320 files:
  0 added, 1 replaced, 1 removed`; the source step took 1 s. The copy's `xsocket.cpp` had the new text and the
  current time, the kit's file kept its time, `README.md` was gone from the copy, and the generated code and build
  folders were still there. Code generation (45 s) and the shaders (2 min 38 s) ran again and Ninja ran 146 steps;
  the rebuild took about 4 min 25 s in all (it was stopped once on the way, as one of the cancel checks). The new
  text was in the built `rexruntimerd.dll` and in the log of the game started from it.
- The SHA-256 of the whole tree (397 MB) took
  1.7 s with the files in Windows' cache, and 68 to 105 s right after the kit was unpacked, while the virus scanner
  read each file for the first time; the checksum over the kit that every run starts with takes the same time.
- Untested: a work folder on another drive than the kit (every file is then a copy and is compared by size and
  SHA-256), and a work folder made by the kit released as 1.1.0-unattended.1 taken over by this one.

## Cancelling a build

Three ways end a build, and each leaves the work folder ready for the next run.

1. **End the process tree.** `taskkill /T /F /PID <pid>` with the process id of `Unattended build.cmd` (or
   `TerminateProcess` on every process of the tree) ends the command file, Python and every tool.
2. **End Python alone.** The run puts itself and every tool it starts into one Windows job that ends with it. A
   launcher that runs `unattended.py` with its own Python ends that one process, and Windows ends bash, CMake,
   Ninja, clang and the shader compilers with it. Ending only the `cmd.exe` of `Unattended build.cmd` leaves Python
   running: use the tree, or the cancel file.
3. **`--cancel-file FILE`.** The run looks for the file twice a second. When it appears the run writes its result
   (`>> result: error 50 cancelled: …` as the last line, the same in `--result`, and `"state": "error"` in
   `--progress-file`), ends every tool and exits with code 50. A file of that name left from an earlier run is
   removed when a run starts, so the launcher creates it only after the start. One that appears while the command
  file downloads Python ends the run as soon as Python starts.

A run that was ended by 1 or 2 writes no result line and no result file; its exit code is the one the launcher
gave, and `--progress-file` still says `running`.

What the next run with the same work folder does:

- While a build runs, `<work>\running.json` holds its process id, its start time and the step it is in. A run that
  ends by itself, finished or failed, removes the file.
- A run that finds the file and a living process with that id and start time ends with exit code 51
  (`work-folder-in-use`).
- A run that finds the file with no such process prints `the last run in this work folder was stopped during the
  step <step>: cleaning up after it`, marks that step and the steps that depend on it as to do, and removes the
  shader steps' scratch folders and half-written record files. Then it carries on: finished steps stay finished,
  and the stopped step runs again from its inputs. The source copy is compared file by file, the game files are
  checked by size, a file copied under the name `<file>.part` is copied again, and Ninja builds again every file its
  log does not show as finished.
- The tools folder recovers the same way: a tool is unpacked beside its folder and moved into place when complete,
  and a download is kept only once its checksum matched.

Checked on 2026-12-20 with one Zombies build that was stopped five times and carried on each time with the same
command:

| Stopped during | How | What followed |
|---|---|---|
| the source copy, 1.5 s in | process tree | The next run copied the 12,634 files that were missing. |
| code generation | Python alone | bash and the code generator ended with it. The next run generated the code again. |
| the shader step, while compiling | `--cancel-file` | Exit code 50 after 0.2 s, the result line last. The next run removed the scratch folders and built the library again. |
| `build-windows`, in CMake's configure step | process tree | The next run configured and compiled: 2 min 51 s. |
| `build-windows`, at Ninja's step 43 of 146 | process tree | The next run compiled the rest: 33 s. |

After each stop no process of the build was left, `running.json` named the step, and the next run printed the
clean-up line. The finished game started from `recomp.json` and ran for 60 seconds. A run against a work folder
whose `running.json` named a living process ended with exit code 51; once that process was gone the next run
cleaned up and finished.

Untested: a stop while the tools are downloaded or unpacked, a stop in the game-files and layout steps, a power
cut, Multiplayer and Campaign, a launcher whose own job forbids a second job (the tools then end only with the
process tree, and a cancel file ends the tree with `taskkill`), and `--cancel-file` with a Python older than 3.11.

## The tools it fetches

`source/tools/install/bootstrap_tools.py` holds the list (`PINS`) with each version, address and SHA-256. Each
checksum is the publisher's own value: the digest GitHub lists for a release file, python.org's file list, PyPI's
file metadata.

| Tool | Pinned version | Download | Used for |
|---|---|---|---|
| Git for Windows | 2.56.1.2 (`Git-…-64-bit.tar.bz2`) | 208 MB, 0.69 GB unpacked | bash: every build script is a bash script |
| CMake | 4.4.6 | 54 MB, 0.16 GB unpacked | the C++ builds |
| Ninja | 1.13.2 | 0.3 MB | the C++ builds |
| LLVM | 20.1.8 (`clang+llvm-…-x86_64-pc-windows-msvc.tar.xz`) | 940 MB, 3.3 GB unpacked | clang, lld-link, llvm-rc. Only `bin/` and `lib/clang/` are unpacked. |
| capstone | 5.0.6 (wheel) | 1.3 MB | `tools/codegen_gaps.py`, the Campaign's code generation. Fetched only when `cp` is built. |
| Python | 3.14.11 (embeddable) | 13 MB | Only when no Python 3.11 or later is installed. |

The sizes are measured, except Python's.

A tool the PC already has in its usual place, in a version the build accepts (CMake 3.25, clang 20), is used as it
is. The build scripts find the fetched tools through `BO2_BASH`, `BO2_CMAKE_DIR`, `BO2_NINJA` and `BO2_LLVM_DIR`,
which `tools/toolchain.sh` already reads; capstone is found through `PYTHONPATH`.

### Microsoft's compiler libraries and the Windows SDK

clang compiles the game against Microsoft's C and C++ headers and links Microsoft's libraries. LLVM ships neither.

1. An installed copy is used when there is one. It is found the way clang finds it: `vswhere`, the registry,
   the usual folders, and the variables of a Visual Studio command prompt. `--portable-only` skips this step: only
   the copy in the tools folder counts then (the kit sets `BO2_MSVC_PORTABLE_ONLY=1` for itself).
2. Without one, and with `--accept-msvc-license`, method `packages` fetches Microsoft's own files into
   `<tools>\msvc`. It reads Microsoft's channel list (`https://aka.ms/vs/17/release/channel`), follows it to the
   package list of Visual Studio 2022, and downloads from Microsoft's servers:
   - the newest toolset's packages `Microsoft.VC.<version>.Tools.HostX64.TargetX64.base`, its English
     `…Tools.HostX64.TargetX64.Res.base`, `…CRT.Headers.base`, `…CRT.x64.Desktop.base`, `…CRT.x64.Store.base` and
     `…CRT.Redist.X64.base` (on 2026-12-20 `<version>` was `14.44.17.14`, which unpacks to `VC\Tools\MSVC\14.44.35207`;
     six files, 111 MB together). `CRT.x64.Store` holds `msvcrt.lib`, `msvcprt.lib` and `vcruntime.lib`, the import
     libraries of the DLL runtime;
   - from the package `Win11SDK_10.0.26100`, nine installer files with the cabinets they name: `Universal CRT
     Headers Libraries and Sources`, `Windows SDK for Windows Store Apps Headers`, `Windows SDK for Windows Store
     Apps Headers OnecoreUap`, `Windows SDK for Windows Store Apps Libs`, `Windows SDK Desktop Headers x86`,
     `Windows SDK Desktop Headers x64`, `Windows SDK Desktop Libs x64`, `Windows SDK OnecoreUap Headers x86` and
     `Windows SDK OnecoreUap Headers x64`.

     Measured: 37 files, 196 MB of the package's 536 MB, for SDK version 10.0.26100.

   Each file is checked against the SHA-256 in Microsoft's package list. The compiler packages are zip files; the
   SDK's installer files are unpacked with `msiexec /a`, which copies files into a folder and installs nothing.
   msiexec needs real paths: it ends with code 1620 when the installer file is reached through a junction and with
   1603 when the target folder is, so the kit resolves the tools folder first. A failed unpack ends the run with
   exit code 21 and a message that starts with `unpacking failed: msiexec ended with code <n>`. Checked on
   2026-12-20: with `--tools` naming a junction to another folder, every tool and Microsoft's files were fetched
   and unpacked into the folder the junction leads to (about 2 minutes), and the build that followed used them.
   The unpack function of the kit released as 1.1.0-unattended.1, run on one of those installer files, ended with
   1620 when the file's path passed through the junction and with 1603 when only the target folder's did. A
   symbolic link, a mapped network drive, and `--work` or `--out` behind a junction in a whole build are untested.
   No
   administrator rights were needed and Windows showed no prompt. Together they unpack to 0.95 GB. ATL and MFC are
   left out: the build uses neither. `vctip.exe`, the helper Microsoft's linker starts to report telemetry, is
   deleted from the copy: CMake's first test links with that linker, and the helper then stayed for minutes after
   the build and kept the tools folder in use. The linker works without it.
3. Method `installer` downloads `vs_BuildTools.exe`, checks its Microsoft signature, and runs it with `--quiet
   --wait --norestart` for `Microsoft.VisualStudio.Workload.VCTools`,
   `Microsoft.VisualStudio.Component.VC.Tools.x86.x64` and `Microsoft.VisualStudio.Component.Windows11SDK.26100`.
   It installs Visual Studio Build Tools for the whole PC (several gigabytes), and Windows asks once for an
   administrator's consent.

How the build finds them: `app/build_windows.sh` and `campaign/build_windows.sh` only name clang to CMake. Nothing
in them, in `tools/toolchain.sh` or in the CMake presets points at Microsoft's files; clang looks for an installed
copy by itself. For the copy in `<tools>\msvc` the kit sets `INCLUDE` and `LIB`, the variables a Visual Studio
command prompt sets, which clang and lld-link read. The build scripts and compiler flags are unchanged. The copy's
runtime DLLs go on `PATH` during the build, so the kit's own tools start on a PC without the Visual C++
Redistributable.

## Disk and time

Measured on the PC named at the top, with everything fetched (`--portable-only`), a disc image, no DLC, and the
tools, work and output folders on one drive.

| | Zombies alone | All three modes |
|---|---|---|
| Downloads | 1.51 GB: 1.20 GB of pinned tools, 0.31 GB from Microsoft (capstone's 1.3 MB only with Campaign) | the same |
| Tools folder | 5.1 GB unpacked; about 6.3 GB at its peak, while LLVM's archive is still there | the same |
| Fetching and unpacking the tools | 1 min 34 s on a fast connection (the 940 MB of LLVM came in 12 s) | the same, once |
| Build | 5 min 40 s | 26 min 13 s |
| Whole first run | about 7 min | 27 min 52 s |
| Work folder at its peak | 5.5 GB | 13.5 GB (7.6 GB of it the game files) |
| Output folder | 3.9 GB | 10.4 GB |
| Work and output together on disk | 5.6 GB | 12.7 GB: the output's game files are hard links into the work folder |

The build steps of the run with all three modes:

| Step | Time |
|---|---|
| copy the source tree | 5 s |
| lay out the game files from the disc image | 4 s |
| decrypt and check the programs | under 1 s |
| generate the C++ of bo2zm | 42 s |
| generate the C++ of the campaign | 20 s |
| shader library of Zombies and Multiplayer (13,667 shaders) | 7 min 24 s |
| shader library of the campaign (19,842 shaders) | 12 min 36 s |
| build bo2zm.exe | 2 min 39 s |
| build bo2cp.exe | 2 min 23 s |
| put the folder together, write recomp.json | under 1 s |

Zombies alone has 4,404 shaders, which take 2 min 13 s. Adding Multiplayer and Campaign to a finished Zombies build
took 24 min 14 s: the tools and the source copy were kept, the code and shader steps ran again, and bo2zm.exe
needed 36 s.

- The free-space check asks for more than the build used: 19 GB for all three modes from a disc image (8 GB for the
  build, 3 GB for the output, and the game files), against a measured 13.5 GB.
- With the output folder on another drive it holds its own copy of the game files.
- Memory: 16 GB or more. The build picks its number of parallel jobs from the PC's memory (16 jobs on the PC
  measured).

## The result file: recomp.json

A successful run writes `<out>\recomp.json`, and the same content to `--result`. The format is meant to fit other
recompiled games too: a launcher needs only this file to list, start and back up a game.

```json
{
 "schema_version": 1,
 "status": "ok",
 "game": {"name": "Call of Duty: Black Ops II", "platform": "xbox360", "title_id": "415608C3"},
 "recomp": {"name": "bo2-360-nx", "version": "1.1.0", "commit": "…", "runtime_built": "…"},
 "target": "windows-x86_64",
 "built_at": "2026-12-20T18:00:18Z",
 "install_dir": "windows/bo2zm",
 "modes": [
  {"id": "zm", "name": "Zombies", "program": "windows/bo2zm/bo2zm.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true", "--net_lan=false", "--bo2zm_test_mode=zm"]},
  {"id": "mp", "name": "Multiplayer", "program": "windows/bo2zm/bo2zm.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true", "--net_lan=false", "--bo2zm_test_mode=mp"]},
  {"id": "cp", "name": "Campaign", "program": "windows/bo2zm/bo2cp.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true", "--net_lan=false"]}
 ],
 "default_mode": "zm",
 "dlc": ["…"],
 "saves": {"path": "windows/bo2zm/user",
           "exclude": ["cache", "logs", "0000000000000000/415608C3/00000002", "0000000000000000/415608C3/Headers"]},
 "inputs": {"accepted_sha256": {"disc/default_mp.xex": "…", "disc/default.xex": "…",
                                "title-update-18/default_mp.xexp": "…",
                                "decrypted/default_mp.image.bin": "…", "decrypted/default.image.bin": "…"}},
 "process": {"relaunches": true, "note": "…", "programs": ["windows/bo2zm/bo2cp.exe", "windows/bo2zm/bo2zm.exe"]},
 "network": {"enabled": false, "solo_arg": "--net_lan=false", "note": "…"},
 "requirements": {"gpu": "Vulkan 1.3", "runtime": "Microsoft Visual C++ Redistributable (x64)",
                  "runtime_included": true}
}
```

| Field | Meaning |
|---|---|
| `schema_version` | 1. A change that breaks readers raises it. |
| `status` | `ok` here. A failed run's `--result` file has `error`, with `exit_code`, `error` (the name from the table above), `stage` and `message`. |
| `game` | The original game: its name, its platform and the platform's title id. |
| `recomp` | The port that was built: its name and version, and the commit and build time of the kit's prebuilt runtime package. |
| `target` | The system the programs run on. |
| `install_dir` | The folder that holds the whole game. Moving it keeps the game working. |
| `modes` | One entry for each built mode. `program`, `working_dir` and every other path in the file are relative to the folder of `recomp.json`, with forward slashes. `args` are the arguments for full-screen play with a controller. |
| `default_mode` | The mode to start when the player picked none. |
| `dlc` | The DLC packs that were installed. |
| `saves.path` | The folder with the player's saves and settings. `saves.exclude` lists what inside it the build or the game can make again (the DLC, caches, logs). |
| `inputs.accepted_sha256` | The checksums of the only game files this port is built from. A launcher can check a dump against the first three before it starts a build. |
| `process` | `relaunches` is true: choosing another mode in the game's menus ends the process and starts the game again as a new one, with the same command line. `programs` are the programs to watch: the game is running while any of them runs. |
| `network` | `enabled` is false: every mode's `args` hold `solo_arg`, so the game starts without network play and Windows Firewall asks nothing. A launcher starts a mode without `solo_arg` for System Link and internet play. See "Network play and Windows Firewall". |
| `requirements` | What the PC needs to play. `runtime_included` is true when the Visual C++ runtime DLLs lie beside the programs: the PC then needs no Redistributable. |

Notes on the arguments:

- The game accepts every setting of its toml file as `--name=value`. Give each option once: when one is repeated the
  game drops every option.
- `--bo2zm_test_mode=zm|mp` starts that mode for this run and leaves the player's saved choice alone. The source
  calls it a test helper. `bo2zm_boot_zombies` is a legacy setting that only seeds the saved choice on the first
  start, so the manifest does not use it.
- Without `--user_data_root` the game keeps its saves in `user` beside the program, because the build creates that
  folder.

## The Visual C++ runtime

The layout step copies Microsoft's runtime DLLs beside the programs, so the game starts on a PC without the Visual
C++ Redistributable.

- The game is four modules that share one runtime: `bo2zm.exe` or `bo2cp.exe`, `rexruntimerd.dll`,
  `TracyClientrd.dll` and `rexgpu-xenosrd.dll`. Their import tables name `MSVCP140.dll`,
  `MSVCP140_ATOMIC_WAIT.dll`, `VCRUNTIME140.dll` and `VCRUNTIME140_1.dll`, and the universal C runtime
  (`api-ms-win-crt-*`), which is part of Windows 10 and 11.
- `step_layout_windows` in `tools/install/bo2zm_install.py` copies those four DLLs (`PC_VC_RUNTIME`) from
  `VC\Redist\MSVC\<version>\x64\Microsoft.VC143.CRT` of the compiler libraries the build used, the fetched copy
  or an installed one. `bootstrap_tools.find_msvc()` returns that folder as `redist`. No build flag changes.
  Microsoft's licence terms for redistributing those DLLs apply.
- Checked: the running programs loaded the four DLLs from their own folder. A PC without the Redistributable was not
  at hand, so that start itself is untested.
- When no redistributable folder is found, nothing is copied, the build still succeeds, and `recomp.json` has
  `"runtime_included": false`.
- The linkage is set nowhere in the build: with `cmake_minimum_required(VERSION 3.25)` CMake's default applies, the
  DLL runtime. A static runtime would give each of the four modules its own copy with its own heap, which is unsafe
  for C++ objects that cross between them.
- The kit's own tools in `runtime/host` (`xexdump.exe`, `rexglue.exe`, `rexruntime.dll`, the shader tools) are
  prebuilt with the DLL runtime. The unattended run puts the fetched runtime DLLs on `PATH` for them.

## Network play and Windows Firewall

Windows Firewall asks about a program the first time it binds a port on every network interface. The game does
that about two seconds after it starts: Black Ops II opens its two System Link sockets at boot, in every mode, and
`XSocket::Bind` in `sdk/src/system/xsocket.cpp` binds them as UDP ports 31000 and 31001 on `0.0.0.0` (the title's
ports 1000 and 1001, moved by `net_system_port_offset`). Windows then shows its "Windows Security" window, once for
each program's path, and allowing access needs a mouse and an administrator. The game opens no listening TCP socket.

The setting `net_lan` (default `true`) decides where those sockets are bound. With `--net_lan=false`:

- the title's sockets and the port for cheat and menu sync (31002) are bound on `127.0.0.1`, which Windows Firewall
  asks nothing about;
- the console reports no network, the state the game already knows from a Switch in flight mode. System Link and
  internet play are off: `online::Start` ends with "This console is not connected to a network" before it sends
  anything;
- solo play and split screen work as before. The game's own client and server talk inside the process.

Every mode in `recomp.json` has `--net_lan=false` in its `args`, so a start from the manifest shows no firewall
window. A launcher that offers network play starts the mode without that argument (`network.solo_arg` names it);
Windows Firewall then asks once for each program. `Play bo2-360-nx.cmd` and the shortcut in the output folder start
the game with network play on, as before. `net_lan = false` in `bo2zm.toml` or `bo2cp.toml` does the same as the
argument.

Checked on 2026-12-20 with a Zombies build in a new folder, which Windows had never seen: started with the
manifest's arguments, the program held `127.0.0.1:31000` and `127.0.0.1:31001`, ran for 60 seconds on its menu with
the same warnings as the build before the change and no error, and Windows showed no window and logged no firewall
rule. The same program started again without `--net_lan=false` held `0.0.0.0:31000` and `0.0.0.0:31001`, and within
a second Windows showed its window and logged two blocking "Query User" rules for the program's path (event 2097 in
the log `Microsoft-Windows-Windows Firewall With Advanced Security/Firewall`). Untested: Campaign (`bo2cp.exe`, which
uses the same socket code), a match played with `--net_lan=false`, and System Link or internet play after allowing
access.

## What remains manual

- Dumping the game. The kit needs the player's own Xbox 360 copy and Title Update 18.
- Accepting Microsoft's licence: the launcher passes `--accept-msvc-license` after the player agreed.
- One administrator consent, only with `--msvc-method installer`.
- The Windows Firewall question, only for network play. The manifest's arguments start the game without it; see
  "Network play and Windows Firewall".
- Publishing a kit: pushing a version tag. See "Making the kit".

## Making the kit

`.github/workflows/release-kit.yml` makes the Windows-only kit when a tag `v<version>` is pushed, and attaches
`bo2-360-nx-<version>-windows-build-kit.zip` and its SHA-256 to the tag's release. The same steps by hand:

1. Download upstream's 1.1.0 kit (`bo2-360-nx-release-1.1.0-switch+windows-build-kit.zip`), check its SHA-256
   against `UPSTREAM_KIT_SHA256` in the workflow, and unpack it.
2. In a clean checkout, copy the folders of the kit's `source/sdk/thirdparty` into `sdk/thirdparty`, keeping the
   files the checkout has.
3. `python -I tools/install/make_kit.py --windows-only --name <name> --source <checkout> --runtime <unpacked
   kit>/runtime --out <folder outside the checkout>`.

The kit then holds this branch's source, the SDK's third-party sources, and upstream's prebuilt host tools
(`runtime/host`: rexglue, xexdump, the shader translator, packer and compilers) with their licences. It is about
100 MB as a zip and holds no game data. `--windows-only` leaves out the Switch driver; `runtime/manifest.json` is
upstream's and still lists the driver's files. A kit made this way on 2026-12-20 built Zombies with
`Unattended build.cmd`; Multiplayer and Campaign from that kit are untested. The workflow itself has not run yet.

## For maintainers

- A new tool version: change `version`, `url` and `sha256` in `PINS` together, and take the checksum from the
  publisher. The Python pin is also in `Unattended build.cmd`.
- `make_kit.py` writes `kit.json` with the kit's name at the kit's root. A build records it in `<work>\kit.json`.
- Microsoft's files follow the live channel of Visual Studio 2022, so the toolset version moves with Microsoft's
  updates. `MSVC_MANIFEST_URL` in `bootstrap_tools.py` pins one package list instead.
- `WORK_BYTES`, `OUT_BYTES` (`unattended_build.py`), `MICROSOFT_BYTES` and each pin's `unpacked_mb`
  (`bootstrap_tools.py`) are measured values, rounded up. Measure again when a pin changes.
- A build under the Windows temporary folder works. Git's bash shows that folder as `/tmp`, and `MSYS_NO_PATHCONV`
  in the caller's environment then breaks the build scripts: leave that variable unset.
