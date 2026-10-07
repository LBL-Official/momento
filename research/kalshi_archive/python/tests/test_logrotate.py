from pathlib import Path

from momento_archive import logrotate as L


def test_rotates_only_over_the_limit_and_keeps_a_bounded_history(tmp_path):
    log = tmp_path / "agent.log"
    log.write_bytes(b"x" * 100)
    assert L.rotate_file(log, max_bytes=1000) is False and not (tmp_path / "agent.log.1").exists()
    for n in range(5):
        log.write_bytes(bytes([65 + n]) * 2000)
        assert L.rotate_file(log, max_bytes=1000, keep=3) is True
        assert log.stat().st_size == 0
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["agent.log", "agent.log.1", "agent.log.2", "agent.log.3"]      # bounded
    assert (tmp_path / "agent.log.1").read_bytes()[:1] == b"E" and (tmp_path / "agent.log.3").read_bytes()[:1] == b"C"


def test_an_open_append_handle_keeps_working_after_rotation(tmp_path):
    log = tmp_path / "collector.log"
    fh = open(log, "ab")                       # what launchd holds
    fh.write(b"a" * 3000)
    fh.flush()
    assert L.rotate_file(log, max_bytes=1000)
    fh.write(b"after")
    fh.flush()
    fh.close()
    assert log.read_bytes() == b"after" and (tmp_path / "collector.log.1").stat().st_size == 3000


def test_rotate_logs_touches_only_log_files_in_the_given_directories(tmp_path):
    (tmp_path / "a.log").write_bytes(b"x" * 50)
    (tmp_path / "tape.mkt").write_bytes(b"x" * 50)
    (tmp_path / "data.parquet").write_bytes(b"x" * 50)
    assert L.rotate_logs([tmp_path], max_bytes=10) == [str(tmp_path / "a.log")]
    assert (tmp_path / "tape.mkt").read_bytes() == b"x" * 50 and (tmp_path / "data.parquet").read_bytes() == b"x" * 50
    assert L.rotate_logs([tmp_path / "missing"]) == []
