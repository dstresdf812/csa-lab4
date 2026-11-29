import logging

import pytest

import machine
import translator

MAX_LOG = 4000
LOG_FORMAT = "%(levelname)-8s %(name)s:%(funcName)s %(message)s"


@pytest.mark.golden_test("golden/*.yml")
def test_translator_and_machine(golden, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    caplog.handler.setFormatter(logging.Formatter(LOG_FORMAT))
    source = tmp_path / "source.lisp"
    input_file = tmp_path / "input.txt"
    target = tmp_path / "target.bin"
    source.write_text(golden["in_source"], encoding="utf-8")
    input_file.write_text(golden["in_stdin"], encoding="utf-8")

    translator.main(str(source), str(target))
    output, ticks = machine.main(str(target), str(input_file))

    assert bytes(output).decode("latin-1") == golden.out["out_output"]
    assert ticks == golden.out["out_ticks"]
    log = caplog.text
    assert log[:MAX_LOG] + "EOF" == golden.out["out_log"]
    assert "\n".join(log.splitlines()[-10:]) == golden.out["out_log_tail"]
    assert target.read_bytes() == golden.out["out_code"]
    assert (
        target.with_suffix(".bin.hex").read_text(encoding="utf-8")
        == golden.out["out_code_hex"]
    )
