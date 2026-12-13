"""Pause, resume and stop a running print. Sends only MQTT 1008 with value 2, 3 or 4.

Each action needs a confirmation and a fresh print state from the printer:
pause and stop while printing, resume and stop while paused. Value 0 starts
the last job again and is never sent. Nothing is sent twice.

The printer sends no answer to this command, and stop can take a while.
There is no emergency stop here. The power switch is the only fast stop.

The command has two known payload forms, nested and flat. Which one a real
M5 obeys through the local broker is not settled, so the form can be chosen
for testing. Nested is the default and is what Unanchored sent before.

Stop can be followed by Cooldown (M104 S0, M140 S0, M106 S0).

Tested against experiments/printer_sim.py only.
"""
from tools import control, motion, transport

VALUE = {"pause": 2, "resume": 3, "stop": 4}
ALLOWED = {"printing": ("pause", "stop"), "paused": ("resume", "stop")}
FORMS = ("nested", "flat")
SENT = {"pause": "Pause", "resume": "Resume", "stop": "Stop"}


class Job:
    def __init__(self, link):
        self.link = link

    def run(self, action, state, confirm=None, form="nested", cooldown=False):
        if action not in VALUE:
            raise ValueError("Unknown print action.")
        if confirm != action:
            raise ValueError("Confirm this printer action.")
        if form not in FORMS:
            raise ValueError("The command form is nested or flat.")
        if action not in ALLOWED.get(state, ()):
            raise ValueError("No recent matching print state. Check the M5.")
        try:
            self.link.command(1008, {"value": VALUE[action], "form": form}, confirmed=True)
        except transport.Blocked as exc:
            raise ValueError(f"Not sent. {exc}.") from None
        except transport.Busy as exc:
            raise motion.Refused(str(exc)) from None
        sent = [f"{action} ({form})"]
        status = (f"{SENT[action]} sent once. The printer does not answer this command. Check the printer."
                  + (" Use the power switch if it must stop now." if action == "stop" else ""))
        if action == "stop" and cooldown:
            self.link.believe(printing=None)            # unknown from here on: only immediate codes pass
            for line in control.plan("cooldown", {}, self.link.model)[0]:
                try:
                    self.link.gcode(line, confirmed=True, timeout=10)
                    sent.append(line)
                except (transport.Unknown, transport.Blocked, transport.Busy):
                    status += f" Cooldown stopped at {line}: no reply. Check the temperatures."
                    break
            else:
                status += " Cooldown sent."
        return {"status": status, "sent": sent}
