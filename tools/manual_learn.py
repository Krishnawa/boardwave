"""The picture of the Learn window. It also presses every experiment's button once."""
from boardwave.learn import LESSONS, Try

w.open_learn(); spin(0.4)
z = w.lessons
for i, x in enumerate(LESSONS):
    z.list.setCurrentRow(i); spin(0.5)
    z.grab().save(str(OUT / f"learn-{i}.png"))
    for t, (fill, run) in zip([p for p in x.parts if isinstance(p, Try)], list(z.buttons)):
        run.click()
        while w.worker:
            spin(0.1)
        got = dict(w.result.summary).get(t.expect[0], "") if w.result else ""
        print("ok " if got.startswith(t.expect[1]) and not errors else "BAD", x.name, "|", t.label, "|", got, errors)
        errors.clear()
z.list.setCurrentRow(2); spin(0.3)
z.buttons[0][1].click()
while w.worker:
    spin(0.1)
z.area.verticalScrollBar().setValue(z.area.verticalScrollBar().maximum()); spin(0.5)
z.grab().save(str(OUT / "learn.png"))
shot("learn-main")
