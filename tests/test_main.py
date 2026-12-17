"""main.py の流れのテスト（通信しない。PubMed・AI・LINE を作りものに差し替える）。"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import config
import history
import line_send
import main
import pubmed
import related
import summarize

NOW = datetime(2026, 11, 19, 7, 17, tzinfo=ZoneInfo("Asia/Tokyo"))  # 木曜
PAPER = {"pmid": "1", "title": "t", "abstract": "a", "journal": "", "year": "", "types": []}
GOOD = {"title_ja": "題", "conclusion": "c", "study": "s", "results": "r", "training": "a", "coaching": "b", "treatment": "c"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    """鍵と記録の場所を差し替え、送った文を集める。"""
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "l")
    monkeypatch.setattr(config, "SENT_FILE", tmp_path / "sent.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    sent = []
    monkeypatch.setattr(line_send, "send", lambda token, text: sent.append(text))
    monkeypatch.setattr(pubmed, "candidates", lambda topic, pmids, log: iter([PAPER, dict(PAPER, pmid="2")]))
    return sent


def test_送れたら記録し_同じ日の予備の実行では送らない(env, monkeypatch):
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: GOOD)
    assert main.main([], now=NOW) == 0
    assert len(env) == 1 and env[0].startswith("【題】")
    assert main.main([], now=NOW) == 0
    assert len(env) == 1
    assert history.load(config.SENT_FILE)[0]["topic"] == "ボディビル"


def test_AI_が駄目なら送らず_番号1で終わる(env, monkeypatch):
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: None)
    with pytest.raises(SystemExit) as e:
        main.main([], now=NOW)
    assert e.value.code == 1 and env == []
    assert history.load(config.SENT_FILE) == []


def test_使えない論文は飛ばして次の論文を送る(env, monkeypatch):
    na = dict(GOOD, useful=False)
    replies = [na, GOOD]
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: replies.pop(0))
    assert main.main([], now=NOW) == 0
    records = history.load(config.SENT_FILE)
    assert [(r["pmid"], r.get("skipped", False)) for r in records] == [("1", True), ("2", False)]


def test_タイトルを訳せなかった論文は飛ばして次の論文を送る(env, monkeypatch):
    replies = [summarize.UNTRANSLATED, GOOD]
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: replies.pop(0))
    assert main.main([], now=NOW) == 0
    records = history.load(config.SENT_FILE)
    assert [(r["pmid"], r.get("skipped", False)) for r in records] == [("1", True), ("2", False)]
    assert len(env) == 1


def test_やり方が書かれていなければ関連する研究を添えて送る(env, monkeypatch):
    monkeypatch.setattr(config, "RELATED_STUDY", True)
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: dict(GOOD, no_method=True))
    monkeypatch.setattr(related, "find", lambda *a, **k: {"pmid": "9", "title": "t", "abstract": "", "text": "別の研究では…"})
    assert main.main([], now=NOW) == 0
    assert "■ 関連する別の研究から（参考）" in env[0]


def test_関連する研究が見つからなくても今日の論文は送る(env, monkeypatch):
    monkeypatch.setattr(config, "RELATED_STUDY", True)
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: dict(GOOD, no_method=True))
    monkeypatch.setattr(related, "find", lambda *a, **k: None)
    assert main.main([], now=NOW) == 0
    assert len(env) == 1 and "関連する別の研究" not in env[0]


def test_関連する研究で思わぬエラーが起きても今日の論文は送る(env, monkeypatch):
    monkeypatch.setattr(config, "RELATED_STUDY", True)
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: dict(GOOD, no_method=True))
    def broken(*a, **k):
        raise KeyError("思わぬ形")
    monkeypatch.setattr(related, "find", broken)
    assert main.main([], now=NOW) == 0
    assert len(env) == 1


def test_スイッチを切れば関連する研究を探さない(env, monkeypatch):
    monkeypatch.setattr(config, "RELATED_STUDY", False)
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: dict(GOOD, no_method=True))
    def must_not_call(*a, **k):
        raise AssertionError("探してはいけない")
    monkeypatch.setattr(related, "find", must_not_call)
    assert main.main([], now=NOW) == 0


def test_LINE_のトークンが無ければ日本語で知らせて終わる(env, monkeypatch, capsys):
    monkeypatch.delenv("LINE_CHANNEL_ACCESS_TOKEN")
    with pytest.raises(SystemExit):
        main.main([], now=NOW)
    assert "LINE_CHANNEL_ACCESS_TOKEN）がありません" in capsys.readouterr().out


def test_夜間_早朝は送らず_番号0で終わる_朝になったら送る(env, monkeypatch):
    # GitHub の定期実行が半日遅れて夜中に動いても、LINE は送らない（2026-12 に 0〜2時に届いた）
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: GOOD)
    for hour in (0, 6, 21, 23):
        assert main.main([], now=NOW.replace(hour=hour, minute=30)) == 0
    assert env == [] and history.load(config.SENT_FILE) == []
    assert main.main([], now=NOW.replace(hour=7, minute=0)) == 0
    assert len(env) == 1


def test_夜間でも送らない試し_dry_run_は動く(env, monkeypatch, capsys):
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: GOOD)
    assert main.main(["--dry-run"], now=NOW.replace(hour=2)) == 0
    assert "送る文" in capsys.readouterr().out and env == []


def test_準備中に21時を過ぎたら送らない(env, monkeypatch):
    # 20:58 に始まり、AI の待ちで 21:05 になったら送らない（記録もしない）
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: GOOD)
    times = iter([NOW.replace(hour=20, minute=58), NOW.replace(hour=21, minute=5)])
    assert main.main([], clock=lambda: next(times)) == 0
    assert env == [] and history.load(config.SENT_FILE) == []


def test_今日もう6本飛ばしていたら_AI_を使わずお休み(env, monkeypatch):
    # 使える論文が無い日に、3時間ごとの実行が AI を使い続けないようにする
    calls = []
    monkeypatch.setattr(summarize, "summarize", lambda *a, **k: calls.append(1) or GOOD)
    for i in range(config.MAX_SKIPPED_PER_DAY):
        history.add(config.SENT_FILE, history.load(config.SENT_FILE), "2026-11-19", "ボディビル",
                    dict(PAPER, pmid=f"s{i}"), skipped=True)
    assert main.main([], now=NOW) == 0
    assert calls == [] and env == []
