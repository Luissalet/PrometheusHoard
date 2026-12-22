"""The programs left on each Spark (the brake and the lookouts) and the message that reaches the phone without help."""

import base64
import json
import os
import random
import signal

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization

pytest.importorskip("fcntl", reason="these programs run on the Sparks")

from prometheus_hoard.house import cool, lookout, webpush  # noqa: E402


# ---------------------------------------------------------------------------------------------- the brake
class Machine:
    """An invented Spark that heats up with its clocks and its work, and switches off at 104."""

    guard = False

    def __init__(self, gpu, cpu, room=38.0, workshop=True):
        self.gpu_load, self.cpu_load, self.room, self.workshop = gpu, cpu, room, workshop
        self.t, self.mhz, self.share, self.paused, self.off, self.calls = 70.0, 2411, 1.0, False, False, []

    def step(self, seconds):
        idle = self.paused and self.workshop
        watts = 12 + (0 if idle else self.gpu_load * 72 * (min(self.mhz or 2411, 2411) / 2411) ** 2.2 + self.cpu_load * 92 * self.share ** 2.2)
        self.t += seconds * (self.room + 0.47 * watts - self.t) / 55
        self.off = self.off or self.t >= 104

    def board(self):
        return self.t + random.uniform(-0.3, 0.3)

    def gpu(self):
        return self.t - 7, self.mhz

    def set_gpu(self, mhz):
        self.calls.append(mhz)
        self.mhz = mhz
        return True

    def set_cpu(self, share):
        self.share = share
        return True

    def guarded(self, path):
        return self.guard

    def heavy(self, seconds=1.0):
        return [(11, 5)]

    def signal(self, pid, start, what):
        self.paused = what == signal.SIGSTOP
        return True


def drive(machine, seconds=2400, conf=None, brake=True):
    random.seed(4)
    clock, state = [1000.0], {}
    b = cool.Brake(conf or {}, state, machine, now=lambda: clock[0])
    if brake:
        b.begin()
    peak = 0.0
    for _ in range(int(seconds / 2)):
        clock[0] += 2
        machine.step(2)
        peak = max(peak, machine.t)
        if brake:
            b.tick()
    return peak, state, b


@pytest.mark.parametrize("room", [38.0, 45.0])
def test_the_machine_that_would_switch_off_stays_on(room):
    free = Machine(1, 1, room)
    drive(free, brake=False)
    assert free.off
    held = Machine(1, 1, room)
    peak, state, _ = drive(held)
    assert not held.off and peak < 99 and state["level"] >= 1 and held.mhz < 2411


def test_with_normal_work_it_does_nothing():
    m = Machine(0.8, 0.1)
    _, state, _ = drive(m)
    assert state["level"] == 0 and m.calls == []             # without a ceiling to put, it does not even touch the clock


def test_it_never_climbs_above_the_ceiling_of_that_spark_and_puts_it_back_after_a_restart():
    m = Machine(1, 1, 45.0)
    _, state, b = drive(m, conf={"ceiling_mhz": 2200})
    assert m.calls[0] == 2200 and max(m.calls) == 2200 and None not in m.calls
    b.off()
    assert m.mhz == 2200


def test_the_last_step_pauses_the_work_and_lets_it_go_on():
    m = Machine(0, 0)
    m.set_gpu = m.set_cpu = lambda value: False              # no sudo: only the pause is left
    clock, state = [1000.0], {}
    b = cool.Brake({}, state, m, now=lambda: clock[0])
    m.t = 99.0
    b.tick()
    assert m.paused and state["paused"] == [(11, 5)] or state["paused"] == [[11, 5]]
    assert state["clocks"] is False
    m.t = 60.0
    for _ in range(40):
        clock[0] += 2
        b.tick()
    assert not m.paused and state["level"] < cool.PAUSE and state.get("paused") in (None, [])


def test_the_guard_of_the_workshop_does_the_pausing_when_it_is_there():
    m = Machine(0, 0)
    m.guard, m.t = True, 99.0
    b = cool.Brake({"ceiling_mhz": 2200}, {}, m, now=lambda: 1000.0)
    b.tick()
    assert b.level == cool.PAUSE and not m.paused and m.mhz == 900


def test_what_a_brake_that_died_left_paused_goes_on_when_the_next_one_starts():
    m = Machine(0, 0)
    m.paused = True
    cool.Brake({}, {"paused": [[11, 5]]}, m).begin()
    assert not m.paused


# ---------------------------------------------------------------------------------------------- the lookouts
class Street:
    def __init__(self, role, **over):
        self.t, self.up, self.sent, self.woke, self.restarts, self.handed = 100_000.0, {"spark3", "other"}, [], [], 0, []
        conf = {"role": role, "name": "Spark3", "hosts": ["spark3"], "witness": ["other"], "macs": ["4c:bb:47:00:00:01"], "since": 0, "order": 1}
        self.look = lookout.Lookout(conf, {}, now=lambda: self.t, up=lambda: 1e6, restart=self.restart, wake=lambda macs: self.woke.append(self.t), answers=lambda h, p: h in self.up,
                                    push=lambda c, m, urgency="high": self.sent.append((m["title"], urgency)) or {"ok": over.get("net", True)}, hand_over=over.get("hand_over") or (lambda event, facts: False))

    def restart(self, unit):
        self.restarts += 1
        return True

    def minutes(self, n, pulse=None):
        for _ in range(n):
            self.t += 60
            self.look.run({"at": self.t} if pulse == "alive" else pulse)


def test_the_far_one_wakes_it_and_calls_once():
    s = Street("far")
    s.minutes(5, "alive")
    s.up.discard("spark3")
    s.minutes(1)
    assert s.woke == []
    s.minutes(60, {"at": s.t})
    assert len(s.woke) == 3 and s.sent == [("La Spark3 no responde", "high")]
    s.up.add("spark3")
    s.minutes(3, "alive")
    assert s.sent[-1] == ("La Spark3 ha vuelto", "normal") and len(s.sent) == 2


def test_the_one_cut_off_is_itself():
    s = Street("far")
    s.up.clear()
    s.minutes(60, {"at": s.t})
    assert s.sent == [] and s.woke == []


def test_whoever_takes_over_does_the_telling():
    calls = []
    s = Street("far", hand_over=lambda event, facts: calls.append((event, facts["spark"], facts["wakes"])) or True)
    s.up.discard("spark3")
    s.minutes(40, {"at": s.t})
    s.up.add("spark3")
    s.minutes(1, "alive")
    assert s.sent == [] and calls[0][0] == "off" and calls[-1] == ("back", "Spark3", 3)


def test_the_near_one_restarts_prometheus_with_patience_and_respects_a_pause():
    s = Street("near")
    s.minutes(20, {"at": s.t, "hold": s.t + 3600})
    assert s.restarts == 0
    s = Street("near")
    s.minutes(70, {"at": s.t})
    assert s.restarts == 3 and s.sent == [("Prometheus no arranca", "high")]
    s.minutes(1, "alive")
    assert s.look.state["tries"] == 0


# ---------------------------------------------------------------------------------------------- the message
def test_the_message_of_the_standard_is_sealed_byte_by_byte():
    """RFC 8291, appendix A."""
    private = ec.derive_private_key(int.from_bytes(webpush.dec("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    body = webpush.seal(b"When I grow up, I want to be a watermelon", "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg",
                        salt=webpush.dec("DGv6ra1nlYgDCS1FRnbzlw"), own=private)
    assert webpush.enc(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_it_is_signed_and_a_phone_that_is_gone_is_told_apart():
    key = ec.generate_private_key(ec.SECP256R1())
    vapid = {"private_key_pem": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode(), "public_key": webpush.enc(webpush._raw(key.public_key()))}
    phone = {"device_name": "demo", "endpoint": "https://push.example/x/1", "keys": {"p256dh": webpush.enc(webpush._raw(ec.generate_private_key(ec.SECP256R1()).public_key())), "auth": webpush.enc(os.urandom(16))}}
    seen = []
    res = webpush.tell({"vapid": vapid, "phones": [phone]}, {"title": "Hola"}, poster=lambda url, body, headers: seen.append(headers) or 201)
    assert res["ok"]
    token = seen[0]["Authorization"].split("t=")[1].split(",")[0]
    text, sig = token.rsplit(".", 1)
    raw = webpush.dec(sig)
    key.public_key().verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), text.encode(), ec.ECDSA(hashes.SHA256()))
    assert json.loads(base64.urlsafe_b64decode(text.split(".")[1] + "=="))["aud"] == "https://push.example"
    gone = webpush.tell({"vapid": vapid, "phones": [phone]}, {"title": "Hola"}, poster=lambda *a: 410)
    assert not gone["ok"] and gone["results"][0]["gone"]
    assert webpush.tell({"vapid": vapid, "phones": [phone]}, {"title": "Hola"}, poster=lambda *a: 0)["offline"]


def test_only_the_last_run_of_a_service_says_why_it_fell(monkeypatch):
    from prometheus_hoard.transport import remote_script
    house = {}
    monkeypatch.setattr("sys.argv", ["house"])
    exec(remote_script("house").split("\ntry:\n    print(json.dumps(main()))")[0], house)
    said = ["Started notas.service - Notas (Hoard Hub placement).", "sqlite3.DatabaseError: database disk image is malformed", "notas.service: Failed with result 'exit-code'.",
            "Started notas.service - Notas (Hoard Hub placement).", "RuntimeError: a component is not there", "notas.service: Main process exited, code=exited, status=3/NOTIMPLEMENTED",
            "notas.service: Failed with result 'exit-code'.", "Stopped notas.service - Notas (Hoard Hub placement).", "Started notas.service - Notas (Hoard Hub placement)."]
    house["sh"] = lambda cmd, timeout=20: (0, "\n".join(said), "")
    assert house["why"]("notas") == {"cause": "", "last": "RuntimeError: a component is not there"}
    said[:] = said[:3]
    assert house["why"]("notas")["cause"] == "damaged"
