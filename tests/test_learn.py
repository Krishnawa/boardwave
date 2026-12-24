"""The lessons: every experiment must run and give the number that its lesson promises."""
from pathlib import Path

import pytest

from boardwave.analyses import BY_KEY, Context
from boardwave.board import load_board
from boardwave.learn import FILES, LESSONS, Try, values_for

TRIES = [(x.name, p) for x in LESSONS for p in x.parts if isinstance(p, Try)]


@pytest.mark.parametrize("name,t", TRIES, ids=[f"{n.split('.')[0]}-{t.label}" for n, t in TRIES])
def test_experiment_gives_what_the_lesson_says(name, t, tmp_path):
    a, board = BY_KEY[t.tool], load_board(FILES / f"{t.board}.kicad_pcb")
    assert set(t.values) <= {f.key for f in a.fields}
    r = a.run(board, values_for(t, a, board), Context(tmp_path, lambda s: None))
    line, start = t.expect
    assert dict(r.summary)[line].startswith(start)


def test_files_are_there():
    for x in LESSONS:
        for p in x.parts:
            if isinstance(p, tuple) and p[0] == "gif":
                assert (FILES / f"{p[1]}.gif").is_file()
    demo = Path(__file__).parents[1] / "examples/demo_board.kicad_pcb"
    assert (FILES / "demo_board.kicad_pcb").read_bytes() == demo.read_bytes()
