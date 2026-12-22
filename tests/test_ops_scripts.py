"""运维脚本：在临时目录里跑真脚本，docker、curl 等用假的，看出错时有没有告警、会不会丢东西。

完整跑一遍的只在 Linux 上跑（CI 会跑）；语法、安装时的提示、定时任务的检查，在 Windows 的 Git Bash 里也跑。
真机上的完整流程（真数据库、真镜像）见 docs/28 第 8 节的实测记录。
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
linux_only = pytest.mark.skipif(sys.platform == "win32", reason="脚本只在 Linux 服务器上用，CI 会跑")


def _bash() -> str | None:
    if sys.platform != "win32":
        return shutil.which("bash")
    git = shutil.which("git")  # 系统自带的 bash 是 WSL 的，看到的路径不一样，要用 Git 里的
    return next((str(b) for p in Path(git).parents if (b := p / "bin" / "bash.exe").exists()), None) if git else None


BASH = _bash()
needs_bash = pytest.mark.skipif(not BASH, reason="没有 bash")

COMPOSE = "services:\n  mongo:\n  backend:\n  web:\n"

FAKES = {
    # 状态都记在 $FAKE 目录：running 是在跑的服务，version 是在跑的版本，bad 是起不来的版本
    "docker": r"""
args="$*"
case "$args" in
  *mongodump*) echo "done dumping geo.users (3 documents)" >&2; echo dump; exit ;;
  *mongorestore*) cat > /dev/null; [ ! -e "$FAKE/restore_fails" ]; exit ;;
  *ttlMonitorEnabled*false*) echo off > "$FAKE/ttl"; exit ;;
  *ttlMonitorEnabled*true*) echo on > "$FAKE/ttl"; exit ;;
  *dropDatabase*) exit ;;
  *countDocuments*) echo "collection users 3"; exit ;;
  *getCollectionNames*) echo 1; exit ;;
  "ps "*) cat "$FAKE/owner" 2>/dev/null; exit ;;
esac
yml=; env=; prev=
for a in "$@"; do
  [ "$prev" = -f ] && yml="$a"; [ "$prev" = --env-file ] && env="$a"; prev="$a"
done
services() { sed -n 's/^  \([a-z]*\):$/\1/p' "$yml"; }
case "$args" in
  *" config --services") services ;;
  *" ps --status running --services") [ ! -e "$FAKE/hang" ] || /bin/sleep 60; cat "$FAKE/running" ;;
  *" up "*)
    v="$(sed -n 's/^GEO_VERSION=//p' "$env")"
    case "$args" in *--remove-orphans*) : > "$FAKE/running" ;; esac
    services >> "$FAKE/running"
    echo "$v" > "$FAKE/version"
    ! grep -q "^${v%-*}$" "$FAKE/bad" ;;
  *" logs "*) for s in mongo backend web; do case "$args" in *backend*) [ $s = mongo ] && continue ;; esac; echo "$s 的日志"; done ;;
esac
""",
    "crontab": 'cat "$FAKE/cron" 2>/dev/null',
    "curl": 'printf \'{"mongo":true,"version":"%s"}\' "$(cat "$FAKE/version")"',
    "python3": 'shift 2; echo "$1 $2" >> "$FAKE/alerts"',
    "sleep": "",
    "timeout": 'shift; exec /usr/bin/timeout 1 "$@"',
}


class Box:
    def __init__(self, tmp: Path) -> None:
        self.root, self.fake, self.bin = tmp / "geo", tmp / "fake", tmp / "bin"
        for d in (self.root, self.fake, self.bin):
            d.mkdir()
        shutil.copytree(ROOT / "ops", self.root / "ops")
        (self.root / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
        (self.root / ".env").write_text("COMPOSE_PROJECT_NAME=geo\nMONGO_DB=geo\nGEO_VERSION=\n", encoding="utf-8")
        pw = self.root / "backup.pass"
        pw.write_text("test-only", encoding="utf-8")
        pw.chmod(0o600)
        for name, body in FAKES.items():
            self.add_fake(name, body)
        for name in ("running", "bad", "alerts"):
            (self.fake / name).write_text("", encoding="utf-8")

    def add_fake(self, name: str, body: str) -> None:
        f = self.bin / name
        f.write_text("#!/usr/bin/env bash\n" + body + "\n", encoding="utf-8")
        f.chmod(0o755)

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.root / "ops" / script), *args], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120,
                              env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE": str(self.fake), **env})

    def release(self, name: str) -> subprocess.CompletedProcess:
        (self.root / "ops" / "VERSION").write_text(name + "\n", encoding="utf-8")
        return self.run("release.sh")

    def set_env(self, key: str, value: str) -> None:
        with (self.root / ".env").open("a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")

    def read(self, name: str) -> str:
        return (self.fake / name).read_text(encoding="utf-8")

    def write(self, name: str, text: str = "") -> None:
        (self.fake / name).write_text(text, encoding="utf-8")


@pytest.fixture()
def box(tmp_path) -> Box:
    if sys.platform == "win32":
        pytest.skip("脚本只在 Linux 服务器上用，CI 会跑")
    return Box(tmp_path)


@pytest.fixture()
def installed(box) -> Box:
    out = box.release("v1")
    assert out.returncode == 0, out.stdout + out.stderr
    return box


# ---- 语法、安装提示、定时任务：Windows 上也跑 ----

@needs_bash
@pytest.mark.parametrize("name", sorted(p.name for p in (ROOT / "ops").glob("*.sh")))
def test_script_has_no_syntax_error(name):
    out = subprocess.run([BASH, "-n"], input=(ROOT / "ops" / name).read_bytes(), capture_output=True)
    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")


def _run_in(tmp_path: Path, code: str) -> str:
    """在一个假的部署目录里跑一段 bash，返回打印的内容。"""
    root = tmp_path / "geo"
    shutil.copytree(ROOT / "ops", root / "ops")
    shutil.copy(ROOT / ".env.example", root)
    out = subprocess.run([BASH, "-c", code], cwd=root, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")
    return out.stdout.decode("utf-8")


@needs_bash
def test_setup_prints_the_cron_lines_and_where_to_keep_the_password(tmp_path):
    fake = "docker() { :; }; flock() { :; }; python3() { :; }; export -f docker flock python3; "
    out = _run_in(tmp_path, fake + "bash ops/setup.sh; pwd -P")
    here = out.splitlines()[-1]
    assert f"\n10 3 * * * cd {here} && ops/backup.sh >> runtime/backup.log 2>&1\n" in out
    assert f"\n*/5 * * * * cd {here} && ops/watch.sh >> runtime/watch.log 2>&1\n" in out
    assert "crontab -e" in out and f"{here}/backup.pass 另存一份到密码管理器" in out
    env = (tmp_path / "geo" / ".env").read_text(encoding="utf-8")
    secret = next(x for x in env.splitlines() if x.startswith("MONGO_PASSWORD=")).split("=")[1]
    assert secret and secret not in out


@needs_bash
@pytest.mark.parametrize("cron, missing", [
    ("", ["ops/backup.sh", "ops/watch.sh"]),
    ("10 3 * * * cd $ROOT && ops/backup.sh\n*/5 * * * * cd $ROOT && ops/watch.sh >> runtime/watch.log 2>&1", []),
    ("10 3 * * * $ROOT/ops/backup.sh\n*/5 * * * * $ROOT/ops/watch.sh", []),
    ("10 3 * * * cd ~/geo && ops/backup.sh\n*/5 * * * * cd ~/geo && ops/watch.sh", []),
    ("10 3 * * * cd \\$HOME/geo && ops/backup.sh\n*/5 * * * * cd \\$HOME/geo && ops/watch.sh", []),
    ("10 3 * * * cd $ROOT && ops/backup.sh", ["ops/watch.sh"]),
    ("#10 3 * * * cd $ROOT && ops/backup.sh\n*/5 * * * * cd $ROOT && ops/watch.sh", ["ops/backup.sh"]),  # 注释掉的不算
    ("10 3 * * * cd ${ROOT}2 && ops/backup.sh\n*/5 * * * * cd ${ROOT}2 && ops/watch.sh", ["ops/backup.sh", "ops/watch.sh"]),  # 是另一套的
])
def test_missing_cron_lines_are_pointed_out(tmp_path, cron, missing):
    code = f'''ROOT="$(pwd -P)"; HOME="$(dirname "$ROOT")"; touch .env
crontab() {{ printf '%s\n' "$FAKE_CRON"; [[ -n "$FAKE_CRON" ]]; }}  # 一条都没有时，真的 crontab -l 也是报错退出
FAKE_CRON="{cron}"
source ops/lib.sh; remind_cron'''
    out = _run_in(tmp_path, code)
    assert [s for s in ("ops/backup.sh", "ops/watch.sh") if f"&& {s} >>" in out] == missing
    assert ("crontab -e" in out) == bool(missing)


def test_release_reminds_of_the_sealed_exam_before_doing_anything(installed):
    out = installed.release("v2")
    assert out.returncode == 0
    assert -1 < out.stdout.index("封存份") < out.stdout.index("先备份")
    assert "crontab -e" in out.stdout
    installed.write("cron", f"10 3 * * * cd {installed.root} && ops/backup.sh\n*/5 * * * * cd {installed.root} && ops/watch.sh\n")
    assert "crontab -e" not in installed.release("v3").stdout


# ---- 告警：硬盘没挂上、写满时，备份和监控脚本自己不能先悄悄退出 ----

@pytest.mark.parametrize("make_unusable", ["missing", "readonly"])
def test_backup_alerts_when_backup_dir_is_unusable(installed, tmp_path, make_unusable):
    d = Path("/proc/no-such-disk")
    if make_unusable == "readonly":
        d = tmp_path / "ro"
        d.mkdir()
        d.chmod(stat.S_IRUSR | stat.S_IXUSR)
    installed.set_env("GEO_BACKUP_DIR", str(d))
    assert installed.run("backup.sh").returncode != 0
    assert "backup_failed" in installed.read("alerts")


@pytest.mark.parametrize("setting", ["GEO_BACKUP_DIR", "GEO_DATA_DIR"])
def test_watch_still_checks_services_when_a_disk_is_missing(installed, setting):
    installed.set_env(setting, "/proc/no-such-disk")
    installed.write("running", "mongo\nweb\n")
    installed.run("watch.sh")
    assert "backend 没有在运行" in installed.read("alerts")


def test_watch_alerts_when_docker_hangs(installed):
    installed.write("hang")
    installed.run("watch.sh")
    assert "Docker 没有响应" in installed.read("alerts")


def test_watch_is_quiet_when_all_is_well(installed):
    out = installed.run("watch.sh")
    assert out.returncode == 0 and "service_down" not in installed.read("alerts")


# ---- 发版 ----

def test_first_install_can_be_retried_after_it_failed(box):
    box.write("bad", "v1\n")
    out = box.release("v1")
    assert out.returncode != 0
    log = next((box.root / "runtime" / "release").glob("failed-v1-*.log")).read_text(encoding="utf-8")
    assert "mongo 的日志" in log, "数据库起不来时，日志里要能看到原因"
    out = box.release("v2")
    assert out.returncode == 0, out.stdout + out.stderr
    assert box.read("alerts") == ""


def test_bad_release_goes_back_and_leaves_nothing_behind(installed):
    installed.write("bad", "v2\n")
    (installed.root / "docker-compose.yml").write_text(COMPOSE + "  extra:\n", encoding="utf-8")
    assert installed.release("v2").returncode != 0
    assert installed.read("version").startswith("v1-")
    assert "extra" not in installed.read("running"), "坏版本多出来的服务还在跑"
    installed.write("alerts")
    installed.run("watch.sh")
    assert "service_down" not in installed.read("alerts"), "退回以后，监控还在按坏版本的服务清单检查"


def test_bad_release_after_an_interrupted_one_goes_back_to_the_last_good_one(installed):
    # 上次发版切换到一半断了线：.env 里写着没有检查过的版本
    installed.set_env("GEO_VERSION", "v2-1")
    (installed.root / "runtime" / "release" / "v2-1.yml").write_text(COMPOSE, encoding="utf-8")
    installed.write("bad", "v2\nv3\n")
    installed.release("v3")
    assert installed.read("version").startswith("v1-")


def test_release_refuses_a_project_name_used_elsewhere(box):
    box.write("owner", "/home/someone/geo\n")
    out = box.release("v1")
    assert out.returncode != 0 and "COMPOSE_PROJECT_NAME" in out.stdout + out.stderr
    assert box.read("running") == ""


# ---- 备份和恢复 ----

def test_restoring_the_oldest_backup_does_not_delete_it(installed):
    before = installed.root / "backups" / "before"
    before.mkdir(parents=True)
    installed.run("backup.sh")
    source = next((installed.root / "backups" / "daily").iterdir())
    for i in (1, 2, 3):
        shutil.copy(source, before / f"geo-before-20260101-00000{i}.tar")
    oldest = before / "geo-before-20260101-000001.tar"
    out = installed.run("restore.sh", str(oldest), "geo", "--overwrite")
    assert out.returncode == 0, out.stdout + out.stderr
    assert oldest.exists()


def test_files_can_be_restored_next_to_alert_marks(installed):
    """新机器上发过测试告警，数据目录里就有告警标记，不能因此不让恢复。"""
    data = installed.root / "runtime" / "artifacts"
    (data / "screenshots" / "a.png").write_bytes(b"x")
    installed.run("backup.sh")
    (data / "screenshots" / "a.png").unlink()
    (data / "alerts").mkdir()
    (data / "alerts" / "mark").touch()
    source = next((installed.root / "backups" / "daily").iterdir())
    cmd = ("restore.sh", str(source), "geo", "--overwrite", "--files", "runtime/artifacts")
    out = installed.run(*cmd)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (data / "screenshots" / "a.png").exists()
    assert installed.run(*cmd).returncode != 0, "已有截图时不能覆盖"


@pytest.mark.parametrize("fails", [False, True])
def test_restore_pauses_mongo_expiry_and_always_turns_it_back_on(installed, fails):
    installed.run("backup.sh")
    if fails:
        installed.write("restore_fails")
    source = next((installed.root / "backups" / "daily").iterdir())
    out = installed.run("restore.sh", str(source), "geo_check", "--overwrite")
    assert (out.returncode != 0) == fails
    assert installed.read("ttl") == "on\n"


def test_keeps_7_daily_4_weekly_and_3_before(installed):
    backups = installed.root / "backups"
    for kind, names in (("daily", [f"2026010{i}" for i in range(1, 10)]), ("weekly", [f"2026-W0{i}" for i in range(1, 7)]),
                        ("before", [f"2026010{i}-000000" for i in range(1, 6)])):
        (backups / kind).mkdir(parents=True)
        for n in names:
            (backups / kind / f"geo-{kind}-{n}.tar").touch()
    assert installed.run("backup.sh").returncode == installed.run("backup.sh", "before").returncode == 0
    left = {kind: sorted(p.name for p in (backups / kind).iterdir()) for kind in ("daily", "weekly", "before")}
    assert {k: len(v) for k, v in left.items()} == {"daily": 7, "weekly": 4, "before": 3}
    assert left["daily"][0] == "geo-daily-20260104.tar", "删的应该是最旧的"


def test_half_copied_weekly_backup_is_not_kept(installed):
    installed.add_fake("cp", 'head -c 10 "$1" > "$2"; exit 1')
    assert installed.run("backup.sh").returncode != 0
    (installed.bin / "cp").unlink()
    assert installed.run("backup.sh").returncode == 0
    daily, weekly = (next((installed.root / "backups" / d).iterdir()) for d in ("daily", "weekly"))
    assert daily.stat().st_size == weekly.stat().st_size


# ---- 从自己电脑传代码 ----

def test_push_can_be_repeated_after_the_connection_dropped(box, tmp_path):
    server, tree = tmp_path / "server", tmp_path / "tree"
    server.mkdir()
    shutil.copytree(box.root / "ops", tree / "ops")
    (tree / "src").mkdir()
    (tree / "src" / "big").write_bytes(os.urandom(300_000))
    box.add_fake("git", f'case "$*" in *archive*) tar -C "{tree}" -c src ops ;; *rev-parse*) echo abc ;; esac')
    box.add_fake("ssh", f'cd "{server}"; if [ -n "$CUT" ]; then head -c 200000 | bash -c "$2"; else bash -c "$2"; fi')
    assert box.run("push-code.sh", "srv", "geo", CUT="1").returncode != 0
    assert box.run("push-code.sh", "srv", "geo").returncode == 0
    assert box.run("push-code.sh", "srv", "geo", CUT="1").returncode != 0
    assert (server / "geo" / "ops" / "backup.sh").exists(), "没传完时，服务器上原来的脚本要还在"
    assert box.run("push-code.sh", "srv", "geo").returncode == 0
    assert (server / "geo" / "ops" / "VERSION").read_text(encoding="utf-8") == "abc\n"
    assert sorted(p.name for p in (server / "geo").iterdir()) == ["ops", "src"]


def test_push_leaves_other_directories_alone(box, tmp_path):
    (tmp_path / "server" / "geo").mkdir(parents=True)
    (tmp_path / "server" / "geo" / "someone.txt").touch()
    box.add_fake("git", f'case "$*" in *archive*) tar -C "{box.root}" -c ops ;; *) echo abc ;; esac')
    box.add_fake("ssh", f'cd "{tmp_path / "server"}"; bash -c "$2"')
    out = box.run("push-code.sh", "srv", "geo")
    assert out.returncode != 0 and "没有动它" in out.stderr
    assert [p.name for p in (tmp_path / "server" / "geo").iterdir()] == ["someone.txt"]


# ---- CI 里的密钥扫描 ----

@linux_only
@pytest.mark.parametrize("name", ["ascii.md", "测试.md"])
def test_secret_scan_reads_files_with_chinese_names(tmp_path, name):
    steps = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["secret-scan"]["steps"]
    scan = next(s["run"] for s in steps if "run" in s)
    leak = "mongodb://" + "root:hunter22" + "@db.example/geo"  # 分开写，免得这份测试自己被扫出来
    (tmp_path / name).write_text(leak, encoding="utf-8")
    subprocess.run("git init -q . && git add -A", shell=True, cwd=tmp_path, check=True)
    out = subprocess.run(["bash", "-e", "-c", scan], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 1, out.stdout
