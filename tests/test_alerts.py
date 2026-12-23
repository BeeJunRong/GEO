"""告警：能发出去、同一件事不重复发、发不出去也不影响正在做的事、地址不进日志。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from geo import alerts

SECRET = "key-should-not-leak"


@pytest.fixture()
def group():
    """假的告警群：记下收到的消息；reply 可改成平台报错时的返回。"""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.received.append(json.loads(body))
            out = json.dumps(self.server.reply).encode()
            self.send_response(self.server.status)
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.received, srv.reply, srv.status = [], {"errcode": 0, "errmsg": "ok"}, 200
    srv.url = f"http://127.0.0.1:{srv.server_port}/send?key={SECRET}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def configure(monkeypatch, tmp_path):
    def use(url: str) -> Path:
        monkeypatch.setattr(alerts, "get_settings", lambda: SimpleNamespace(
            alert_webhook_url=url, alert_state_dir=str(tmp_path / "alerts")))
        return tmp_path / "alerts"
    return use


def test_not_configured_returns_false(configure):
    state = configure("")
    assert alerts.send_alert("service_down", "网页打不开") is False
    assert not state.exists()


def test_message_has_kind_title_and_detail(configure, group):
    configure(group.url)
    assert alerts.send_alert("backup_failed", "数据库备份失败", "磁盘满了") is True
    text = group.received[0]["text"]["content"]
    for part in ("GEO", "备份失败", "数据库备份失败", "磁盘满了"):
        assert part in text


@pytest.mark.parametrize("url", [
    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x",
    "https://oapi.dingtalk.com/robot/send?access_token=x",
])
def test_wecom_and_dingtalk_format(url):
    assert alerts.build_payload(url, "你好") == {"msgtype": "text", "text": {"content": "你好"}}


def test_feishu_format():
    url = "https://open.feishu.cn/open-apis/bot/v2/hook/x"
    assert alerts.build_payload(url, "你好") == {"msg_type": "text", "content": {"text": "你好"}}


def test_feishu_success_reply(configure, group):
    configure(group.url)
    group.reply = {"code": 0, "msg": "success"}
    assert alerts.send_alert("collect_failed", "采集暂停") is True


def test_same_thing_sent_once_in_30_minutes(configure, group):
    configure(group.url)
    assert alerts.send_alert("service_down", "网页打不开", "第 1 次") is True
    assert alerts.send_alert("service_down", "网页打不开", "第 2 次") is False
    assert len(group.received) == 1
    assert alerts.send_alert("service_down", "数据库连不上") is True
    assert alerts.send_alert("backup_failed", "网页打不开") is True


def test_sent_again_after_30_minutes(configure, group):
    state = configure(group.url)
    alerts.send_alert("service_down", "网页打不开")
    mark = next(state.iterdir())
    os.utime(mark, (time.time() - 29 * 60,) * 2)
    assert alerts.send_alert("service_down", "网页打不开") is False
    os.utime(mark, (time.time() - 31 * 60,) * 2)
    assert alerts.send_alert("service_down", "网页打不开") is True


def test_failed_send_does_not_block_next_one(configure, group):
    configure(group.url)
    group.reply = {"errcode": 93000, "errmsg": "invalid webhook url"}
    assert alerts.send_alert("service_down", "网页打不开") is False
    group.reply = {"errcode": 0}
    assert alerts.send_alert("service_down", "网页打不开") is True


@pytest.mark.parametrize("status,reply", [(404, {"errcode": 0}), (200, "<html>登录</html>"), (200, {})])
def test_strange_replies_count_as_failure(configure, group, status, reply):
    configure(group.url)
    group.status, group.reply = status, reply
    assert alerts.send_alert("service_down", "网页打不开") is False


@pytest.mark.parametrize("url", [
    f"http://127.0.0.1:9/send?key={SECRET}",  # 连不上
    f"不是网址?key={SECRET}",
    f"ftp://127.0.0.1/send?key={SECRET}",
    f"http://[bad/send?key={SECRET}",
])
def test_never_raises_and_never_logs_address(configure, caplog, capfd, url):
    configure(url)
    with caplog.at_level("DEBUG"):
        assert alerts.send_alert("service_down", "网页打不开") is False
    out = capfd.readouterr()
    assert caplog.records, "发不出去要留下记录"
    assert SECRET not in caplog.text + out.out + out.err


def test_broken_settings_do_not_raise(monkeypatch):
    def boom():
        raise RuntimeError("配置坏了")
    monkeypatch.setattr(alerts, "get_settings", boom)
    assert alerts.send_alert("service_down", "网页打不开") is False


def test_still_sends_when_state_dir_unusable(monkeypatch, tmp_path, group):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    monkeypatch.setattr(alerts, "get_settings", lambda: SimpleNamespace(
        alert_webhook_url=group.url, alert_state_dir=str(tmp_path / "file" / "alerts")))
    assert alerts.send_alert("service_down", "网页打不开") is True


def test_command_line_shares_state_between_processes(tmp_path, group):
    """运维脚本从命令行发，和后端、采集进程共用同一份记录。"""
    env = {**os.environ, "PYTHONPATH": str(Path(alerts.__file__).parents[1]), "PYTHONIOENCODING": "utf-8",
           "ALERT_WEBHOOK_URL": group.url, "GEO_ALERT_STATE_DIR": str(tmp_path / "alerts")}
    cmd = [sys.executable, "-m", "geo.alerts", "backup_failed", "备份失败", "步骤：导出数据库"]
    first, second = (subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8") for _ in range(2))
    assert (first.returncode, second.returncode) == (0, 1), first.stderr
    assert len(group.received) == 1
    assert SECRET not in first.stdout + first.stderr + second.stdout + second.stderr
