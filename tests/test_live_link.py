# -*- coding: utf-8 -*-
"""回归：填入直播链接即可录制本场直播。

覆盖：链接解析（直播页/短链/主页/TikTok）、画质挑选、后台线程取流后真起录制、
没开播时不起录制、短链跟跳转、菜单项存在。
"""
import io
import json
import os
import sys
import time
import traceback
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import douyin_client as client
import douyin_monitor as core

RESULT = {"ok": True, "checks": []}


def check(name, ok, extra=None):
    RESULT["checks"].append({"name": name, "ok": bool(ok), "extra": extra})
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        RESULT["ok"] = False


PUMP = {"root": None}


def wait(fn, timeout=6.0):
    """等条件成立，同时泵 Tk 事件（队列里的 live_start 要靠主线程派发）"""
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        if PUMP["root"] is not None:
            try:
                PUMP["root"].update()
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.05)
    return False


def main():
    # ---------- ① 解析 ----------
    cases = [
        ("https://live.douyin.com/123456789", ("douyin", "web_rid", "123456789")),
        ("7- 复制打开抖音 https://live.douyin.com/987654321 看看", ("douyin", "web_rid", "987654321")),
        ("https://v.douyin.com/iAbCdEf/", ("douyin", "short", "https://v.douyin.com/iAbCdEf")),
        ("https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmnop",
         ("douyin", "sec", "MS4wLjABAAAAabcdefghijklmnop")),
        ("https://www.tiktok.com/@some_one/live", ("tiktok", "unique", "some_one")),
    ]
    for raw, want in cases:
        got = core.parse_live_target(raw)
        check("解析 %s" % raw[:34],
              bool(got) and (got["platform"], got["kind"], got["value"]) == want, got)
    check("没有链接时返回 None", core.parse_live_target("一句话没有链接") is None,
          core.parse_live_target("一句话没有链接"))

    # ---------- ② 画质挑选 ----------
    info = {"flv": {"ORIGIN": "f0", "FULL_HD1": "f1", "SD1": "f2"},
            "hls": {"FULL_HD1": "h1", "HD1": "h2"}, "hls_default": "hd"}
    q, label, flv, hls = core.pick_live_quality(info, "FULL_HD1")
    check("选原画实质用源流", (q, flv, label) == ("ORIGIN", "f0", "源画质"), (q, flv, label))
    q2, _l2, _f2, h2 = core.pick_live_quality(info, "HD1")
    check("指定高清时用 HD1 的 hls", q2 == "HD1" and h2 == "h2", (q2, h2))
    q3, _l3, _f3, h3 = core.pick_live_quality({"flv": {}, "hls": {"SD1": "s"}}, "")
    check("没有原画时退回可用档位", q3 == "SD1" and h3 == "s", (q3, h3))

    # ---------- ③ UI：菜单项 + 对话框 ----------
    root = tk.Tk()
    root.withdraw()
    app = client.App(root)
    root.update_idletasks()
    PUMP["root"] = root

    labels = []
    settings = app.settings_menu
    for i in range(settings.index("end") + 1):
        if settings.type(i) == "cascade" and settings.entrycget(i, "label") == "直播":
            sub = settings.nametowidget(settings.entrycget(i, "menu"))
            for j in range(sub.index("end") + 1):
                if sub.type(j) != "separator":
                    labels.append(sub.entrycget(j, "label"))
    check("直播菜单有「录制直播链接…」", "录制直播链接…" in labels, labels)

    app.open_live_link_dialog()
    root.update_idletasks()
    win = getattr(app, "live_link_win", None)
    check("对话框能打开", win is not None and win.winfo_exists(), "win_exists")
    check("对话框里有输入框和开始按钮",
          hasattr(app, "live_link_text") and hasattr(app, "live_link_btn"),
          (hasattr(app, "live_link_text"), hasattr(app, "live_link_btn")))

    # ---------- ④ 后台线程 → 真起录制 ----------
    class FakeDY(object):
        platform = "douyin"

        def __init__(self, live=None, prof=None, redirect=""):
            self._live = live
            self._prof = prof or {}
            self._redirect = redirect

        def reload_cookie(self):
            return None

        def resolve_redirect(self, url):
            return self._redirect or url, ""

        def fetch_profile(self, spec):
            return self._prof

        def fetch_live(self, rid):
            return self._live

    started = []

    def fake_start(payload):
        started.append(payload)

    real_on_live_start = app.on_live_start
    app.on_live_start = fake_start
    app.get_client = lambda *_a, **_k: FakeDY(
        live={"room_id": "777", "title": "第一场", "nickname": "主播A",
              "flv": {"ORIGIN": "http://f/0.flv"}, "hls": {"ORIGIN": "http://h/0.m3u8"}})
    app.check_lock = app.check_lock          # 复用真锁

    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://live.douyin.com/123456789")
    app.start_live_link_record()
    check("线程跑完后起了录制", wait(lambda: bool(started)), started)
    if started:
        p = started[0]
        check("payload 带 key/nickname/画质/地址",
              p.get("key", "").startswith("manual:douyin:777")
              and p.get("nickname") == "主播A" and p.get("quality") == "ORIGIN"
              and p.get("flv") == "http://f/0.flv", p)
        check("payload 带直播间标题", p.get("title") == "第一场", p.get("title"))

    # ---------- ⑤ 没开播 / 识别不出来 ----------
    started[:] = []
    app.get_client = lambda *_a, **_k: FakeDY(
        live={"room_id": "888", "flv": {}, "hls": {}})   # 房间有信息但无流
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://live.douyin.com/111111")
    app.start_live_link_record()
    check("没有拉流地址时不录制", wait(lambda: "失败" in (app.live_link_status_var.get() or "")
                                   or "处理完" in (app.live_link_status_var.get() or "")),
          app.live_link_status_var.get())
    check("没拉流地址时 started 仍为空", not started, started)

    started[:] = []
    app.get_client = lambda *_a, **_k: FakeDY(live=None)
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://live.douyin.com/222222")
    app.start_live_link_record()
    check("接口返回空（未开播）时提示未开播",
          wait(lambda: "没有在直播" in (app.live_link_status_var.get() or "")),
          app.live_link_status_var.get())

    # ---------- ⑥ 主页链接：未开播直接跳过 ----------
    started[:] = []
    app.get_client = lambda *_a, **_k: FakeDY(
        prof={"nickname": "主播B", "live_status": 0},
        live={"room_id": "999", "flv": {"ORIGIN": "x"}})
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmnop")
    app.start_live_link_record()
    check("主页链接但未开播 → 不录制", wait(lambda: "没有在直播" in (app.live_link_status_var.get() or "")
                                    or "处理完" in (app.live_link_status_var.get() or "")),
          app.live_link_status_var.get())
    check("主页未开播时 started 为空", not started, started)

    # ---------- ⑦ 主页链接在播 → 用 short_id 取流 ----------
    started[:] = []
    seen_rid = []

    class FakeDY3(FakeDY):
        def fetch_profile(self, spec):
            return {"nickname": "主播C", "live_status": 1, "short_id": "555"}

        def fetch_live(self, rid):
            seen_rid.append(rid)
            return {"room_id": "555", "title": "在播", "nickname": "主播C",
                    "flv": {"FULL_HD1": "http://f/1.flv"}, "hls": {}}

    app.get_client = lambda *_a, **_k: FakeDY3()
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://www.douyin.com/user/MS4wLjABAAAAabcdefghijklmnop")
    app.start_live_link_record()
    check("主页在播时会用 short_id 拉流", wait(lambda: bool(started)), started)
    check("拉流用的是 short_id", seen_rid == ["555"], seen_rid)

    # ---------- ⑧ 短链跟跳转 ----------
    started[:] = []

    class FakeDY4(FakeDY):
        def resolve_redirect(self, url):
            return "https://live.douyin.com/313131", ""

        def fetch_live(self, rid):
            return {"room_id": rid, "title": "短链场", "flv": {"SD1": "http://f/sd.flv"}}

    app.get_client = lambda *_a, **_k: FakeDY4()
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "https://v.douyin.com/ZXCVBN/")
    app.start_live_link_record()
    check("短链跳转后能起录制", wait(lambda: bool(started)), started)
    check("短链最终用的房间号", started and started[0]["key"].endswith("313131"), started)

    # ---------- ⑨ 一段文案里多条链接 ----------
    started[:] = []
    app.get_client = lambda *_a, **_k: FakeDY(
        live={"room_id": "1212", "flv": {"ORIGIN": "http://f/x.flv"}})
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0",
                              "看这个 https://live.douyin.com/121212\n"
                              "还有 https://live.douyin.com/121212\n"
                              "无效行 without link")
    app.start_live_link_record()
    check("重复链接只录一次", wait(lambda: "处理完" in (app.live_link_status_var.get() or ""))
          and len(started) == 1, (started, app.live_link_status_var.get()))

    # ---------- ⑩ 完全没链接 ----------
    started[:] = []
    app.live_link_text.delete("1.0", "end")
    app.live_link_text.insert("1.0", "这里啥也没有")
    app.start_live_link_record()
    check("没有链接时给出提示", "没认出" in (app.live_link_status_var.get() or ""),
          app.live_link_status_var.get())

    app.on_live_start = real_on_live_start
    try:
        win.destroy()
    except Exception:  # noqa: BLE001
        pass
    root.destroy()

    io.open(os.path.join(HERE, "_live_link_res.json"), "w", encoding="utf-8").write(
        json.dumps(RESULT, ensure_ascii=False, indent=2))
    print("RESULT_OK" if RESULT["ok"] else "RESULT_FAIL")
    print("checks=%d failed=%d" % (len(RESULT["checks"]),
                                   sum(1 for c in RESULT["checks"] if not c["ok"])))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("RESULT_FAIL")