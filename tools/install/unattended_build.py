"""The build kit without questions: one command builds the Windows game and writes a result a program can read.

The kit's "Unattended build.cmd" runs it (through unattended.py at the kit's root). A launcher starts that one
command with the player's game files folder and waits for it to end. It asks nothing and reads no input: it checks
the game files, fetches the tools that are missing into the kit's tools folder (bootstrap_tools.py), checks them,
builds with bo2zm_install.py, and writes <out>/recomp.json, which says where the programs are and how to start
them. docs/unattended.md has the whole description.

  python unattended.py --game-files <folder> [--game-files <folder> ...] [--out <folder>] [--work <folder>]
                       [--modes zm,mp,cp] [--tools <folder>] [--skip-bootstrap] [--result <file>]
                       [--cancel-file <file>] [options]

  --game-files FOLDER   a folder with the game, Title Update 18 and the DLC, in any layout; repeat it for several
                        folders (default: the kit's Game Files folder)
  --out FOLDER          where the finished game goes: <out>/windows/bo2zm (default: build in the kit)
  --work FOLDER         where the build works; a path without spaces (default: work in the kit). The build never
                        picks a folder of its own at the root of a drive.
  --modes M             zm (Zombies), mp (Multiplayer), cp (Campaign), comma-separated (default: zm,mp,cp, the
                        whole game)
  --tools FOLDER        where fetched tools are kept (default: tools in the kit)
  --skip-bootstrap      download nothing: use the tools that are installed or already in the tools folder
  --result FILE         also write the result here, for a failed run too
  --progress-file FILE  also write the newest progress here as JSON (percent, stage, step, state)
  --cancel-file FILE    end the run when this file appears: every tool the run started ends with it, and the exit
                        code is 50. A file of that name left from an earlier run is removed at the start.
  --accept-msvc-license you accept Microsoft's licence for Visual Studio Build Tools
                        (https://go.microsoft.com/fwlink/?LinkId=2179911): when no Visual Studio with the C++ tools
                        and no Windows SDK is installed, Microsoft's compiler libraries and Windows SDK are fetched
                        from Microsoft. Without this option such a PC ends with exit code 20.
  --msvc-method M       packages (default): Microsoft's files go into the tools folder, without administrator
                        rights. installer: Microsoft's Build Tools installer runs without its windows; Windows asks
                        once for an administrator's consent.
  --portable-only       fetch the pinned tools and Microsoft's files even when this PC has its own: an installed
                        Visual Studio is left alone
  --allow-unverified    accept a tool download whose pin has no SHA-256
  --keep-downloads      keep the tool archives after unpacking
  --ignore-disk-space   build even when the free-space estimate says there is too little room
  --no-dlc, --jobs N, --no-lto, --low-memory, --redo STEP   as in bo2zm_install.py

Exit codes:
   0  the game is built and recomp.json is written
   1  an unexpected error (the message says what)
   2  the command line is wrong
  10  the game files were not found
  11  the game files are not the ones this port is built from (a checksum differs)
  12  Title Update 18 was not found
  20  a tool is missing (the message names each one)
  21  a tool could not be downloaded, its download failed the checksum, or it could not be unpacked
  30  a build step failed (the message names the step and its log)
  40  there is not enough free disk space
  50  the run was cancelled with --cancel-file
  51  another build is running in the work folder

The out, work and tools folders are used by their real paths: a junction or symbolic link on the way is resolved
first, and the lines printed show the resolved path.

Cancelling: end the whole process tree, or create the file named with --cancel-file. The run puts itself and its
tools in one Windows job, so ending this Python process ends them too. The next run with the same work folder cleans
up after the stopped step and runs it again.

Each stage prints one line that starts with ">> stage"; the last line starts with ">> result". Everything between is
the build's own progress, with one line ">> progress <percent> <stage> <step>" each time the percentage of the whole
run, the stage or the build step changes.

This file starts on Python 3.6 and later: with a Python older than 3.11 it fetches Python's embeddable package into
the tools folder and runs itself again with it.
"""
import argparse
import ctypes
import datetime
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bootstrap_tools  # noqa: E402

OK, UNEXPECTED, USAGE = 0, 1, 2
GAME_FILES_MISSING, WRONG_GAME_FILES, TITLE_UPDATE_MISSING = 10, 11, 12
TOOL_MISSING, TOOL_DOWNLOAD_FAILED = 20, 21
BUILD_FAILED = 30
DISK_SPACE = 40
CANCELLED, WORK_IN_USE = 50, 51
EXIT_NAMES = {OK: "ok", UNEXPECTED: "unexpected-error", USAGE: "usage", GAME_FILES_MISSING: "game-files-missing",
              WRONG_GAME_FILES: "wrong-game-files", TITLE_UPDATE_MISSING: "title-update-missing",
              TOOL_MISSING: "tool-missing", TOOL_DOWNLOAD_FAILED: "tool-download-failed",
              BUILD_FAILED: "build-failed", DISK_SPACE: "disk-space", CANCELLED: "cancelled",
              WORK_IN_USE: "work-folder-in-use"}
KIND_CODES = {"build": BUILD_FAILED, "tools": TOOL_MISSING, "game-files": GAME_FILES_MISSING,
              "title-update": TITLE_UPDATE_MISSING, "checksum": WRONG_GAME_FILES, "busy": WORK_IN_USE}

MANIFEST_NAME = "recomp.json"
SCHEMA_VERSION = 1
GAME_NAME = "Call of Duty: Black Ops II"
# What the build writes besides the game files, with every mode: the source copy, the generated C++, the object
# files and debug information of two programs and the SDK, and the shaders while they are compiled. Measured on
# 2026-12-20 with all three modes: the work folder peaked at 13.5 GB, 7.6 GB of it the game files, so about 6 GB
# is the build's own; the value below leaves room. The output folder is hard links into the work folder on the same
# drive, plus the programs and shader libraries (2.5 GB).
WORK_BYTES = 8 * 1000 ** 3
OUT_BYTES = 3 * 1000 ** 3
STAGES = ("game-files", "tools", "check", "disk-space", "build", "manifest")
# Starts the game with its sockets on the loopback address (net_lan in sdk/src/system/xsocket.cpp), so Windows
# Firewall has nothing to ask about. A launcher leaves this argument out to turn System Link and internet play on.
SOLO_ARG = "--net_lan=false"
# Set for the run that a Python older than 3.11 starts with the fetched Python: a cancel file is new by then.
SECOND_PYTHON_VARIABLE = "BO2_UNATTENDED_SECOND_PYTHON"
# Set by the command file, which removes an old cancel file before it may spend time on downloading Python.
CANCEL_CLEARED_VARIABLE = "BO2_UNATTENDED_CANCEL_CLEARED"

# Progress: where each stage begins on the scale from 0 to 100, and the seconds each build step took on the PC
# measured on 2026-12-20 (docs/unattended.md). A step that is not listed counts as one second.
STAGE_START = {"game-files": 0, "tools": 2, "check": 12, "disk-space": 13, "build": 14, "manifest": 99}
STEP_SECONDS = {"source": 5, "game": 4, "codegen": 42, "codegen-campaign": 20, "shaders": 444,
                "shaders-campaign": 756, "build-windows": 159, "build-windows-campaign": 143}
SHADERS_ZOMBIES_SECONDS = 133  # the shaders step with Zombies alone
SHADERS_COMPILE_SHARE = 0.8    # the counted part of a shaders step; the zones are read and translated before it
DOWNLOAD_MB = 1510             # every pinned tool and Microsoft's files
STEP_LINE = re.compile(r"^\[(\d+)/(\d+)\] ")
PART_LINE = re.compile(r"^\s+\[?(\d+)(?:/| of )(\d+)\b")
PERCENT_LINE = re.compile(r"^\s+(?:\S+: )?(\d+) %")
DOWNLOAD_LINE = re.compile(r": downloading (?:\d+ cabinets )?\((\d+) MB\)$")


def say(text=""):
    print(text, flush=True)


class Progress:
    """Standard output with progress lines added. Every line goes through unchanged; after a line that moves the
    run forward comes ">> progress <percent> <stage> <step>", and the same goes to --progress-file. The percentage
    is of the whole run and never goes back; it is an estimate from measured times."""

    def __init__(self, run, stream, path):
        self.run, self.stream, self.path = run, stream, path
        self.pending = ""
        self.closed = False  # set once the result is reported: the result line is then the last line
        self.shown = None
        self.percent = 0
        self.step, self.part = "-", 0.0
        self.steps, self.index, self.done_seconds, self.total_seconds = None, None, 0.0, 0.0
        self.got_mb, self.item_mb = 0.0, 0.0

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        if self.closed:
            return len(text)
        count = self.stream.write(text)
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            try:
                self.line(line)
            except Exception:  # noqa: BLE001 - a line this reader does not understand never stops a build
                pass
        return count

    def seconds(self, name):
        if name == "shaders" and "mp" not in self.run.args.modes:
            return SHADERS_ZOMBIES_SECONDS
        return STEP_SECONDS.get(name, 1)

    def line(self, line):
        stage = self.run.stage
        if line.startswith(">> stage "):
            self.step, self.part = "-", 0.0
        elif line.startswith(">> "):
            return
        elif stage == "tools":
            self.download_line(line)
        elif stage == "build":
            self.build_line(line)
        self.show(stage)

    def download_line(self, line):
        started = DOWNLOAD_LINE.search(line)
        part = PERCENT_LINE.match(line)
        if started:
            self.got_mb += self.item_mb
            self.item_mb = float(started.group(1))
            self.part = 0.0
        elif part:
            self.part = int(part.group(1)) / 100
        elif line.endswith(": unpacking"):
            self.part = 1.0

    def build_line(self, line):
        new_step = STEP_LINE.match(line)
        if new_step:
            if self.steps is None:
                self.steps = [s.name for s in self.run.inst.steps()]
                self.total_seconds = float(sum(self.seconds(n) for n in self.steps))
            if self.index is not None:
                self.done_seconds += self.seconds(self.steps[self.index])
            self.index = int(new_step.group(1)) - 1
            self.step, self.part = self.steps[self.index], 0.0
            if line.endswith(": done earlier"):
                self.part = 1.0
            return
        if self.index is None:
            return
        part = PART_LINE.match(line)
        percent = PERCENT_LINE.match(line)
        if line.startswith("    done in "):
            now = 1.0
        elif part and int(part.group(2)):
            now = int(part.group(1)) / int(part.group(2))
            if self.step.startswith("shaders"):
                now = 1 - SHADERS_COMPILE_SHARE + SHADERS_COMPILE_SHARE * now
        elif percent:
            now = int(percent.group(1)) / 100
        else:
            return
        self.part = max(self.part, min(now, 1.0))

    def show(self, stage, state="running"):
        if stage not in STAGE_START:
            return
        begin = STAGE_START[stage]
        end = min([v for v in STAGE_START.values() if v > begin] or [100])
        share = 0.0
        if stage == "tools":
            share = min((self.got_mb + self.item_mb * self.part) / DOWNLOAD_MB, 1.0)
        elif stage == "build" and self.index is not None and self.total_seconds:
            share = (self.done_seconds + self.seconds(self.step) * self.part) / self.total_seconds
        self.percent = max(self.percent, min(int(begin + (end - begin) * share), end))
        if state == "ok":
            self.percent = 100
        now = (self.percent, stage, self.step, state)
        if now == self.shown:
            return
        if now[:3] != (self.shown or ())[:3]:
            self.stream.write(">> progress {} {} {}\n".format(self.percent, stage, self.step))
            self.stream.flush()
        self.shown = now
        if self.path:
            try:
                write_json(os.path.abspath(self.path), {"schema_version": SCHEMA_VERSION, "state": state,
                                                        "percent": self.percent, "stage": stage, "step": self.step})
            except OSError:
                pass

    def finish(self, state):
        self.show(self.run.stage, state)


class Stop(Exception):
    """Ends the run with an exit code and a message."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


class Run:
    def __init__(self, args):
        self.args = args
        self.kit = os.path.abspath(args.kit)
        # The real paths: Windows Installer refuses a tools folder that is reached through a junction, and the
        # build's own records then name one folder whatever link led to it.
        real = bootstrap_tools.real_path
        self.out = real(args.out or os.path.join(self.kit, "build"))
        self.work = real(args.work or os.path.join(self.kit, "work"))
        self.tools = real(args.tools or os.path.join(self.kit, "tools"))
        self.game_dirs = [os.path.abspath(g) for g in (args.game_files or [os.path.join(self.kit, "Game Files")])]
        self.stage = None
        self.inst = None
        self.install = None  # the bo2zm_install module, imported once Python is new enough

    def begin(self, stage, text):
        self.stage = stage
        say(">> stage {}/{} {}: {}".format(STAGES.index(stage) + 1, len(STAGES), stage, text))

    # --- Stages ----------------------------------------------------------------------------------------------------

    def work_folder(self):
        """The work folder in a form without spaces. The build engine moves a work folder whose path has spaces to
        the root of its drive; here such a path is refused, so nothing is ever written outside the folders named."""
        os.makedirs(self.work, exist_ok=True)
        if " " in self.work:
            short = self.install.short_path(self.work)
            if " " in short:
                raise Stop(USAGE, "the work folder {} has spaces in its path and Windows gives it no short name: "
                                  "name a folder without spaces with --work".format(self.work))
            self.work = short

    def game_files(self):
        self.begin("game-files", "looking for the game, Title Update 18 and the DLC in " + ", ".join(self.game_dirs))
        for folder in self.game_dirs:
            if not os.path.isdir(folder):
                raise Stop(GAME_FILES_MISSING, "the game files folder {} does not exist".format(folder))
        build_args = ["--out", self.out, "--work", self.work, "--kit", self.kit, "--target", "windows",
                      "--modes", ",".join(self.args.modes)]
        for folder in self.game_dirs:
            build_args += ["--game-files", folder]
        for flag in ("no_dlc", "no_lto", "low_memory"):
            if getattr(self.args, flag):
                build_args.append("--" + flag.replace("_", "-"))
        if self.args.jobs:
            build_args += ["--jobs", str(self.args.jobs)]
        if self.args.redo:
            build_args += ["--redo", self.args.redo]
        self.inst = self.install.Installer(self.install.parser().parse_args(build_args))
        self.inst.state["game_files"] = list(self.game_dirs)
        problems = self.inst.find_inputs()
        if problems:
            raise Stop(KIND_CODES.get(self.inst.input_problem, GAME_FILES_MISSING), "; ".join(problems))
        found = self.inst.found
        say("   game: {}".format(self.inst.game.label()))
        say("   Title Update 18: {}".format(found.tu18))
        say("   DLC: {}".format(", ".join(p.display_name for p in self.inst.packages) or "none"))

    def need(self):
        return bootstrap_tools.BUILD_TOOLS + (("capstone",) if "cp" in self.args.modes else ())

    def fetch_tools(self):
        download = not self.args.skip_bootstrap
        self.begin("tools", ("fetching the missing tools into " if download else "looking for the tools in ")
                   + self.tools)
        if self.args.portable_only:  # every later look for Microsoft's files sees only the tools folder
            os.environ[bootstrap_tools.PORTABLE_ONLY_VARIABLE] = "1"
        status = bootstrap_tools.detect_microsoft(self.tools)
        if download:
            need = bootstrap_tools.download_bytes(self.tools, self.need(), self.args.portable_only)
            if status["missing"] and self.args.accept_msvc_license and self.args.msvc_method == "packages":
                need += bootstrap_tools.MICROSOFT_BYTES
            free = free_space(self.tools)
            if need and free < need and not self.args.ignore_disk_space:
                raise Stop(DISK_SPACE, "the tools need about {} in {}, and {} is free"
                           .format(gb(need), self.tools, gb(free)))
        try:
            found = bootstrap_tools.bootstrap(self.tools, self.need(), download, self.args.allow_unverified,
                                              self.args.portable_only, self.args.keep_downloads)
        except bootstrap_tools.BootstrapError as e:
            raise Stop(TOOL_DOWNLOAD_FAILED, str(e))
        os.environ.update(bootstrap_tools.environment(found))
        os.environ["BO2_TOOLS_DIR"] = self.tools
        # Microsoft's libraries: an installed copy is used; without one they are fetched when the licence is accepted.
        if status["missing"] and download:
            try:
                status = bootstrap_tools.acquire_microsoft(self.tools, status, self.args.accept_msvc_license,
                                                           self.args.msvc_method, self.args.keep_downloads)
            except bootstrap_tools.BootstrapError as e:
                raise Stop(TOOL_MISSING if e.kind == "missing" else TOOL_DOWNLOAD_FAILED, str(e))
        runtime = bootstrap_tools.runtime_path(status)
        if runtime:  # the kit's own tools start with these DLLs on a PC without the Visual C++ Redistributable
            os.environ["PATH"] = runtime + os.pathsep + os.environ.get("PATH", "")

    def check(self):
        self.begin("check", "checking the tools")
        problems = self.inst.check_tools()
        if problems:
            raise Stop(TOOL_MISSING, "; ".join(problems))
        for piece, label in (("msvc", "MSVC x64 tools"), ("sdk", "Windows SDK")):
            found = self.inst.microsoft[piece]
            say("   {}: {} {}".format(label, found["folder"], found["version"]))

    def disk_space(self):
        self.begin("disk-space", "checking the free disk space")
        for folder, need in self.space_needs().items():
            free = free_space(folder)
            say("   {}: about {} needed, {} free".format(folder, gb(need), gb(free)))
            if free < need and not self.args.ignore_disk_space:
                raise Stop(DISK_SPACE, "the build needs about {} in {}, and {} is free"
                           .format(gb(need), folder, gb(free)))

    def space_needs(self):
        """{folder: bytes} for the work and output folders; one entry when both are on the same drive. Steps that
        are already done still count, so a run that carries on needs less than this says."""
        inst = self.inst
        game = self.install.game_files.estimate(inst.game, inst.modes, inst.found)
        # The game files are hard links when the game is an extracted folder on the work folder's drive.
        linked = inst.game.kind == "folder" and same_drive(inst.game.path, self.work)
        work = WORK_BYTES + (0 if linked else game)
        if same_drive(self.work, self.out):
            return {self.work: work + OUT_BYTES}
        return {self.work: work, self.out: OUT_BYTES + game}

    def build(self):
        self.begin("build", "building {} for Windows in {}".format(", ".join(self.args.modes), self.work))
        try:
            self.inst.run()
        except self.install.BuildError as e:
            raise Stop(KIND_CODES.get(e.kind, BUILD_FAILED), self.step_text() + str(e))
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
            # game_files.prepare raises RuntimeError for a game copy or title update that is not the expected one.
            wrong_files = isinstance(e, RuntimeError) and self.inst.current_step in ("game", "decrypt")
            raise Stop(WRONG_GAME_FILES if wrong_files else BUILD_FAILED,
                       self.step_text() + "{}: {}".format(type(e).__name__, e))
        for mode in self.programs():
            if not os.path.isfile(os.path.join(self.out, *mode["program"].split("/"))):
                raise Stop(BUILD_FAILED, "the build ended without {}".format(mode["program"]))

    def step_text(self):
        step = self.inst.current_step
        if not step:
            return ""
        return "step {} (log: {}): ".format(step, os.path.join(self.inst.work, "logs", step + ".log"))

    # --- The manifest ----------------------------------------------------------------------------------------------

    def programs(self):
        """One entry for each built mode. Zombies and Multiplayer are one program, which starts in the mode named by
        bo2zm_test_mode for this run only and leaves the player's saved choice alone; Campaign is its own program.
        Every mode starts without network play (SOLO_ARG). Each option is given once: the game drops every option
        when one is repeated."""
        folder = "windows/bo2zm"
        modes = []
        for mode in self.args.modes:
            exe = "bo2cp.exe" if mode == "cp" else "bo2zm.exe"
            args = ["--fullscreen=true", SOLO_ARG] + ([] if mode == "cp" else ["--bo2zm_test_mode=" + mode])
            modes.append({"id": mode, "name": self.install.game_files.MODES[mode], "program": folder + "/" + exe,
                          "working_dir": folder, "args": args})
        return modes

    def kit_info(self):
        info = {"name": bootstrap_tools.NAME, "version": None, "commit": None, "runtime_built": None}
        try:
            with open(os.path.join(self.inst.source, "app", "CMakeLists.txt"), encoding="utf-8") as f:
                m = re.search(r'VERSION\s+"([^"]+)"', f.read())
            info["version"] = m.group(1) if m else None
        except OSError:
            pass
        try:
            with open(os.path.join(self.inst.runtime, "manifest.json"), encoding="utf-8") as f:
                runtime = json.load(f)
            info["commit"], info["runtime_built"] = runtime.get("commit"), runtime.get("built")
        except (OSError, ValueError):
            pass
        return info

    def manifest(self):
        gf, install = self.install.game_files, self.install
        title = "{:08X}".format(gf.TITLE_ID)
        accepted = {"disc/default_mp.xex": gf.DISC_XEX_SHA256, "disc/default.xex": gf.DISC_CAMPAIGN_XEX_SHA256,
                    "title-update-18/default_mp.xexp": gf.TU18_XEXP_SHA256,
                    "decrypted/default_mp.image.bin": install.TU18_IMAGE_SHA256,
                    "decrypted/default.image.bin": install.TU18_CAMPAIGN_IMAGE_SHA256}
        modes = self.programs()
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "ok",
            "game": {"name": GAME_NAME, "platform": "xbox360", "title_id": title},
            "recomp": self.kit_info(),
            "target": "windows-x86_64",
            "built_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "install_dir": "windows/bo2zm",
            "modes": modes,
            "default_mode": modes[0]["id"],
            "dlc": list(self.inst.state.get("dlc", [])),
            "saves": {
                "path": "windows/bo2zm/user",
                # Inside the saves folder, what the build or the game can make again.
                "exclude": ["cache", "logs", "0000000000000000/{}/00000002".format(title),
                            "0000000000000000/{}/Headers".format(title)],
            },
            "inputs": {"accepted_sha256": accepted},
            "process": {
                "relaunches": True,
                "note": "Choosing another mode in the game's menus ends this process and starts the game again as a "
                        "new one (bo2zm.exe or bo2cp.exe in the install folder, with the same command line). The "
                        "game is still running while any program of install_dir runs.",
                "programs": sorted({m["program"] for m in modes}),
            },
            "network": {
                "enabled": False,
                "solo_arg": SOLO_ARG,
                "note": "With solo_arg the game opens no port on the network, so Windows Firewall asks nothing. "
                        "Start a mode without solo_arg for System Link and internet play: Windows Firewall then "
                        "asks once for each program, and allowing access needs a mouse and an administrator.",
            },
            "requirements": {"gpu": "Vulkan 1.3", "runtime": "Microsoft Visual C++ Redistributable (x64)",
                             "runtime_included": self.runtime_included()},
        }

    def runtime_included(self):
        """Whether the Visual C++ runtime DLLs lie beside the programs, so the PC needs no Redistributable."""
        folder = os.path.join(self.out, "windows", "bo2zm")
        return all(os.path.isfile(os.path.join(folder, name)) for name in self.install.PC_VC_RUNTIME)

    def write_manifest(self):
        path = os.path.join(self.out, MANIFEST_NAME)
        self.begin("manifest", "writing " + path)
        data = self.manifest()
        write_json(path, data)
        return data

    # --- Driver ----------------------------------------------------------------------------------------------------

    def go(self):
        import bo2zm_install
        self.install = bo2zm_install
        self.work_folder()
        self.game_files()
        self.fetch_tools()
        self.check()
        self.disk_space()
        self.build()
        return self.write_manifest()


def gb(size):
    return "{:.1f} GB".format(size / 1e9)


def existing(path):
    path = os.path.abspath(path)
    while not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def free_space(path):
    import shutil
    return shutil.disk_usage(existing(path)).free


def same_drive(a, b):
    try:
        return os.stat(existing(a)).st_dev == os.stat(existing(b)).st_dev
    except OSError:
        return False


def write_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def modes_list(value):
    items = [m for m in re.split(r"[\s,]+", value) if m]
    if "all" in items:
        items = ["zm", "mp", "cp"]
    bad = [m for m in items if m not in ("zm", "mp", "cp")]
    if bad or not items:
        raise argparse.ArgumentTypeError("expected one or more of zm, mp, cp (got {!r})".format(value))
    return [m for m in ("zm", "mp", "cp") if m in items]


def parser():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False)
    p.add_argument("--kit", required=True, help=argparse.SUPPRESS)
    p.add_argument("--game-files", action="append")
    p.add_argument("--out")
    p.add_argument("--work")
    p.add_argument("--modes", type=modes_list, default=["zm", "mp", "cp"])
    p.add_argument("--tools")
    p.add_argument("--skip-bootstrap", action="store_true")
    p.add_argument("--result")
    p.add_argument("--progress-file")
    p.add_argument("--cancel-file")
    p.add_argument("--accept-msvc-license", action="store_true")
    p.add_argument("--msvc-method", choices=bootstrap_tools.METHODS, default="packages")
    p.add_argument("--portable-only", action="store_true")
    p.add_argument("--allow-unverified", action="store_true")
    p.add_argument("--keep-downloads", action="store_true")
    p.add_argument("--ignore-disk-space", action="store_true")
    p.add_argument("--no-dlc", action="store_true")
    p.add_argument("--jobs", type=int)
    p.add_argument("--no-lto", action="store_true")
    p.add_argument("--low-memory", action="store_true")
    p.add_argument("--redo")
    return p


def own_job():
    """Puts this process into a new Windows job that ends its processes when its last handle closes. Every tool the
    run starts joins the job, and this process holds the only handle: when it ends, or is killed, Windows ends the
    tools too, so nothing keeps writing into the work folder. Returns the handle, or None when Windows refuses (the
    tools then end only with the whole process tree)."""
    if os.name != "nt":
        return None

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("user_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong), ("flags", ctypes.c_ulong),
                    ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", ctypes.c_ulong),
                    ("affinity", ctypes.c_size_t), ("priority", ctypes.c_ulong), ("scheduling", ctypes.c_ulong),
                    ("io", ctypes.c_ulonglong * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                    ("peak_job", ctypes.c_size_t)]
    try:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        job = kernel32.CreateJobObjectW(None, None)
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if job and kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) \
                and kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            return job
    except (OSError, AttributeError):
        pass
    return None


def watch_cancel_file(path, job, report):
    """Ends the run when the file appears. report() writes the result; then the job ends, with this process and
    every tool in it, with exit code CANCELLED. Without a job the process tree is ended with taskkill."""
    def watch():
        while not os.path.exists(path):
            time.sleep(0.5)
        report()
        if job:
            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            kernel32.TerminateJobObject(job, CANCELLED)
        else:
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(os.getpid())], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os._exit(CANCELLED)
    threading.Thread(target=watch, daemon=True).start()


def close_input():
    """Points standard input at the null device, for this process and every tool it starts: nothing can wait for a
    key."""
    try:
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        sys.stdin = open(os.devnull)
    except OSError:
        pass


def newer_python(run, argv):
    """Runs this command again with the embeddable Python from the tools folder. Returns its exit code."""
    wanted = ".".join(map(str, bootstrap_tools.PYTHON_MIN))
    if run.args.skip_bootstrap and not bootstrap_tools.unpacked(run.tools, "python"):
        raise Stop(TOOL_MISSING, "Python {} or later is needed (this is {})".format(wanted, sys.version.split()[0]))
    say(">> python: this is Python {}; fetching Python {} into {}".format(
        sys.version.split()[0], bootstrap_tools.PINS["python"]["version"], run.tools))
    try:
        folder = bootstrap_tools.ensure("python", run.tools, True, run.args.allow_unverified,
                                        run.args.keep_downloads)
    except bootstrap_tools.BootstrapError as e:
        raise Stop(TOOL_DOWNLOAD_FAILED, str(e))
    return subprocess.call([os.path.join(folder, "python.exe"), os.path.abspath(sys.argv[0])] + list(argv),
                           stdin=subprocess.DEVNULL, env=dict(os.environ, **{SECOND_PYTHON_VARIABLE: "1"}))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = parser().parse_args(argv)  # a wrong command line ends here with exit code 2
    close_input()
    for stream in (sys.stdout, sys.stderr):  # a folder name the PC's code page lacks is printed as \\uXXXX
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    run = Run(args)
    code, message, manifest = OK, "", None
    progress = sys.stdout = Progress(run, sys.stdout, args.progress_file)
    job = own_job()
    once = threading.Lock()

    def report(code, message, manifest=None):
        """The result line, the progress file's last state and the result file. Returns the exit code. Only the
        first call reports: a cancelled run has one result."""
        once.acquire()
        progress.finish("ok" if code == OK else "error")
        if progress.pending:  # the result line starts a line of its own
            progress.stream.write("\n")
        progress.closed = True
        out = progress.stream
        if code == OK:
            result = manifest
            out.write(">> result: ok {}\n".format(os.path.join(run.out, MANIFEST_NAME)))
        else:
            result = {"schema_version": SCHEMA_VERSION, "status": "error", "exit_code": code,
                      "error": EXIT_NAMES[code], "stage": run.stage, "message": message}
            lines = message.splitlines() or [""]
            if len(lines) > 1:  # a failed step's message ends with the tail of its log
                out.write(message + "\n")
            out.write(">> result: error {} {}: {}\n".format(code, EXIT_NAMES[code], lines[0]))
        if args.result:
            try:
                write_json(os.path.abspath(args.result), result)
            except OSError as e:
                out.write("   the result file {} could not be written: {}\n".format(args.result, e))
                code = code or UNEXPECTED
        out.flush()
        return code

    if args.cancel_file:
        cancel = os.path.abspath(args.cancel_file)
        cleared = os.environ.get(SECOND_PYTHON_VARIABLE) or os.environ.get(CANCEL_CLEARED_VARIABLE)
        if os.path.isfile(cancel) and not cleared:  # left by an earlier run
            os.chmod(cancel, stat.S_IWRITE)
            os.remove(cancel)
        if sys.version_info >= bootstrap_tools.PYTHON_MIN:  # with an older Python the second run watches
            watch_cancel_file(cancel, job, lambda: report(CANCELLED, "the run was cancelled: the cancel file {} "
                                                                     "appeared".format(cancel)))
    try:
        if sys.version_info < bootstrap_tools.PYTHON_MIN:
            return newer_python(run, argv)  # that run writes the result
        manifest = run.go()
    except Stop as e:
        code, message = e.code, e.message
    except KeyboardInterrupt:
        code, message = UNEXPECTED, "stopped"
    except Exception as e:  # noqa: BLE001 - the caller reads the exit code and the result file, never a traceback
        import traceback
        traceback.print_exc()
        code, message = UNEXPECTED, "{}: {}".format(type(e).__name__, e)
    return report(code, message, manifest)


if __name__ == "__main__":
    sys.exit(main())
