from clock import ReplayClock
MARKS = [{"t": 100, "kind": "tip"}, {"t": 200, "kind": "half"}, {"t": 150, "kind": "timeout"}, {"t": 180, "kind": "score"}, {"t": 290, "kind": "final"}]

def test_tick_speed_and_pause():
    c = ReplayClock(0, 300, MARKS, start=10); c.tick(1.0); assert c.t == 10
    c.play(); c.set_speed(10); assert c.tick(0.5) == 15.0
    c.pause(); assert c.tick(1) == 15.0

def test_tick_cap_so_a_sleeping_tab_cannot_jump_the_game():
    c = ReplayClock(0, 3000, start=0); c.play(); c.set_speed(30); c.tick(600); assert c.t == 60.0   # 2 s of wall time x 30

def test_clamp_and_stop_at_end():
    c = ReplayClock(0, 50, start=40); c.play(); c.set_speed(30); c.tick(1.0); assert c.t == 50 and not c.playing
    assert c.seek(-5) == 0 and c.seek(99) == 50

def test_marks_next_prev_jump():
    c = ReplayClock(0, 300, MARKS, start=0)
    assert c.next_mark()["kind"] == "tip" and c.next_mark("half")["t"] == 200
    c.seek(160); assert c.next_mark("timeout") is None and c.prev_mark("timeout")["t"] == 150
    m = c.jump("half"); assert m["t"] == 200 and c.t == 200 and not c.playing
    assert c.jump("half") is None                                   # no later halftime
    assert c.jump("tip", -1)["t"] == 100

def test_step_pauses_and_clamps():
    c = ReplayClock(0, 100, start=50); c.play(); assert c.step(-80) == 0 and not c.playing
