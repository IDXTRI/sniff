"""The page: only for this computer, and nothing in a file becomes part of its code."""

import http.client
import json
import re
import threading

import pytest

from sniff import cli, demos, writers
from sniff.analyze import analyze
from sniff.page import payload, single_file
from sniff.server import serve


@pytest.fixture(scope="module")
def port():
    server = serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def ask(port, method="GET", path="/", body=None, **headers):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    connection.request(method, path, body, headers)
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return answer, data


def test_page_files_and_headers(port):
    for path in ("/", "/app.js", "/style.css", "/fonts/atkinson.woff2", "/api/demos"):
        answer, data = ask(port, path=path)
        assert answer.status == 200 and data
        assert "default-src 'none'" in answer.headers["Content-Security-Policy"] and "unsafe" not in answer.headers["Content-Security-Policy"]
    for path in ("/../pyproject.toml", "/fonts/../../cli.py", "/api/demo/../x", "/nothing"):
        assert ask(port, path=path)[0].status == 404


@pytest.mark.parametrize("headers", [dict(Host="evil.example"), dict(Host="127.0.0.1"), dict(Origin="http://evil.example"), dict(Origin="null")])
def test_strangers_are_turned_away(port, headers):
    assert ask(port, **headers)[0].status == 403
    assert ask(port, "POST", "/api/read", b"0,1\n", **headers)[0].status == 403


def test_another_site_cannot_send_files(port):
    assert ask(port, "POST", "/api/read", b"0,1\n", Sec_Fetch_Site="cross-site")[0].status == 403


def test_reading_a_file_over_the_page(port):
    answer, data = ask(port, "POST", "/api/read?name=--demo%20%3Cb%3E", writers.to_sigrok(demos.recording("weather")))
    data = json.loads(data)
    assert answer.status == 200 and data["title"] == "--demo <b>" and not data["simulated"]
    assert data["buses"][0]["talkers"][0]["name"] == "BME280"


def test_problems_come_back_as_sentences(port):
    answer, data = ask(port, "POST", "/api/read?name=x", b"a,b\n0,1\n1,1\n")
    assert answer.status == 422 and json.loads(data)["needs_rate"]
    answer, data = ask(port, "POST", "/api/read?name=x&rate=nan", b"a,b\n0,1\n1,1\n")
    assert answer.status == 422 and "between" in json.loads(data)["problem"]
    assert ask(port, "POST", "/api/read?rate=abc", b"0")[0].status == 400
    answer, _ = ask(port, "POST", "/api/read", None, Content_Length=str(10**9))
    assert answer.status == 413


def test_single_file_holds_everything_and_a_hostile_name_stays_text():
    recording = demos.recording("middle")
    recording.channels[0].name = "</script><script>alert(1)</script>"
    text = single_file([payload(analyze(recording), "<img src=x onerror=alert(1)>")])
    assert "</script><script>alert" not in text and "<img" not in text
    assert text.count("<script") == 2
    assert not re.search(r"(src|href)=[\"']?https?:", text)
    assert "innerHTML" not in text and "insertAdjacentHTML" not in text


def test_every_demo_has_sentences_or_a_reason():
    for demo in demos.DEMOS:
        data = payload(analyze(demos.recording(demo.id)), demo.title)
        assert data["sentences"] or data["remarks"]
        json.dumps(data, allow_nan=False)
        for sentence in data["sentences"]:
            assert 0 <= sentence["start"] <= sentence["end"] <= data["total"]
            assert all(b >= a for a, b, *_ in sentence["cells"])


def test_command_line(tmp_path, capsys, monkeypatch):
    def run(*words):
        monkeypatch.setattr("sys.argv", ["sniff", *map(str, words)])
        return cli.main(), capsys.readouterr()

    for end in (".sniff", ".sr", ".vcd", ".csv"):
        assert run("demo", "weather", "--out", tmp_path / f"a{end}")[0] == 0
        code, said = run("read", tmp_path / f"a{end}")
        assert code == 0 and "BME280" in said.out and "°C" in said.out
    assert run("read", tmp_path / "a.sr", "--html", tmp_path / "a.html")[0] == 0
    assert "BME280" in (tmp_path / "a.html").read_text("utf8")
    (tmp_path / "bad.vcd").write_bytes(b"\0\0\0")
    code, said = run("read", tmp_path / "bad.vcd")
    assert code == 1 and "not a recording" in said.err
    assert run("read", tmp_path / "missing")[0] == 1


def test_a_name_cannot_steer_the_terminal():
    recording = demos.recording("slow")
    recording.channels[0].name = "\x1b[2Jgone"
    from sniff.analyze import as_dict
    assert "\x1b" not in cli.tell(as_dict(analyze(recording)))
