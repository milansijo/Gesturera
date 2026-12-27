import torch, pytest, random
import pandas as pd
from datetime import timedelta
import jwt
from pydantic import ValidationError
from backend import auth, inference, schemas
from backend.steady import Slide, SmoothPrediction, SteadySign
from src import infer
from src.model import LandmarkModel, SignLanguageModel
from src.data_loader import CustomLandmarkDataset, held_out, load_v2

def test_password_hash_roundtrip():
    h = auth.get_password_hash("abc12345"); assert h != "abc12345" and auth.verify_password("abc12345", h) and not auth.verify_password("x", h)
def test_password_salted(): assert auth.get_password_hash("a") != auth.get_password_hash("a")
def test_token_roundtrip():
    p = jwt.decode(auth.create_access_token({"sub": "a@b.co"}), auth.SECRET_KEY, algorithms=["HS256"]); assert p["sub"] == "a@b.co" and "exp" in p
def test_expired_token():
    with pytest.raises(jwt.ExpiredSignatureError): jwt.decode(auth.create_access_token({"sub": "a"}, timedelta(seconds=-5)), auth.SECRET_KEY, algorithms=["HS256"])
def test_bad_email():
    with pytest.raises(ValidationError): schemas.UserCreate(email="nope", password="x")
def test_normalize_origin_and_scale():
    o = inference.normalize_landmarks([random.uniform(-3, 3) for _ in range(63)])
    assert len(o) == 63 and o[:3] == [0, 0, 0] and max(map(abs, o)) == pytest.approx(1)
def test_normalize_zero(): assert inference.normalize_landmarks([0.0]*63) == [0.0]*63
def test_normalize_translation_scale_invariant():
    r = [random.random() for _ in range(63)]
    assert inference.normalize_landmarks([v*2+5 for v in r]) == pytest.approx(inference.normalize_landmarks(r))
@pytest.mark.parametrize("n,i", [(24, 63), (26, 126)])
def test_model_shape(n, i): assert LandmarkModel(n, i)(torch.randn(4, i)).shape == (4, n)
def test_existing_repo_test_intent(): assert SignLanguageModel(num_classes=24, input_size=63)(torch.randn(2, 63)).shape == (2, 24)
def test_checkpoint_loads():
    r = inference.load_model(); assert r["status"] == "loaded" and r["num_classes"] == len(r["classes"]); assert not inference.isl_model.training
def test_missing_model_is_an_error(monkeypatch):
    before = inference.isl_model; monkeypatch.setattr(inference, "MODEL_PATH", "models/none.pth")
    with pytest.raises(FileNotFoundError): inference.load_model()
    assert inference.isl_model is before
def test_no_model_no_prediction(monkeypatch):
    monkeypatch.setattr(inference, "isl_model", None); assert inference.predict([0.5]*63, None) is None
class Steady:
    """Feeds predictions 33 ms apart (None: no hand) and collects the stable signs."""
    def __init__(self): self.t = 0.0; self.steady = SteadySign(lambda: self.t); self.out = []
    def feed(self, *signs):
        for s in signs:
            self.t += .033
            if s is None: self.steady.hand_lost()
            elif self.steady.predicted(s): self.out.append(s)
        return self.out
    def away(self, seconds): self.feed(None); self.t += seconds - .033
@pytest.mark.parametrize("every", [14, 6])
def test_steady_ignores_dropped_frames(every): assert Steady().feed(*(["A"]*(every-1) + [None])*20) == ["A"]
def test_steady_ignores_misreads(): assert Steady().feed(*(["A"]*13 + ["B"])*20) == ["A"]
def test_steady_same_sign_twice():
    s = Steady(); s.feed(*["A"]*40); s.away(2); assert s.feed(*["A"]*40) == ["A", "A"]
def test_steady_two_signs(): assert Steady().feed(*["A"]*40, *["B"]*40) == ["A", "B"]
def test_steady_threshold(): s = Steady(); assert s.feed(*["A"]*7) == [] and s.feed("A") == ["A"]
@pytest.mark.parametrize("gap,expected", [(.4, ["A"]), (.6, [])])
def test_steady_streak_reset(gap, expected): s = Steady(); s.feed(*["A"]*7); s.away(gap); assert s.feed("A") == expected
@pytest.mark.parametrize("gap,expected", [(.6, ["A"]), (.8, ["A", "A"])])
def test_steady_repeat_reset(gap, expected): s = Steady(); s.feed(*["A"]*12); s.away(gap); assert s.feed(*["A"]*30) == expected
def test_steady_cooldown():
    s = Steady(); s.feed(*["A"]*8); start = s.t; n = 0
    while len(s.out) < 2: s.feed("B"); n += 1
    assert n > 8 and .4 <= s.t - start < .44
def test_steady_keeps_first_absence_time():
    s = Steady(); s.feed(*["A"]*12); s.feed(*[None]*60); assert s.feed(*["A"]*12) == ["A", "A"]  # repeated "no hand" messages don't restart the clock
def test_steady_rules_match_frontend():
    import re, pathlib; from backend import steady; js = pathlib.Path("frontend/src/pages/Workspace.jsx").read_text("utf8")
    ms = {k: int(v) for k, v in re.findall(r"const ([A-Z_]+) = (\d+);", js)}
    assert (ms["STEADY_THRESHOLD"], ms["APPEND_COOLDOWN_MS"], ms["STREAK_RESET_MS"], ms["REPEAT_RESET_MS"]) == (steady.STEADY_THRESHOLD, steady.COOLDOWN_SECONDS*1000, steady.STREAK_RESET_SECONDS*1000, steady.REPEAT_RESET_SECONDS*1000)
def test_steady_unsure_frames_restart_the_streak():
    s = Steady(); s.feed(*["A"]*7); s.steady.unsure(); assert s.feed(*["A"]*7) == [] and s.feed("A") == ["A"]
def test_steady_unsure_does_not_allow_a_repeat():
    s = Steady(); s.feed(*["A"]*8)
    for _ in range(90): s.t += .033; s.steady.unsure()  # the hand stays visible for 3 s
    assert s.feed(*["A"]*30) == ["A"]
def slides(xs, dt=.033, noise=0.0):
    """Moves one hand along xs (in palm lengths) and counts the slides."""
    import random; rnd = random.Random(1); t = [0.0]; s = Slide(lambda: t[0]); hand = [0, 0, 0]*21; hand[9*3+1] = -.2/.75; n = 0
    for x in xs: t[0] += dt; n += s.finished([v + (.2*(x + rnd.gauss(0, noise)) if i % 3 == 0 else 0) for i, v in enumerate(hand)])
    return n
def path(start, end, frames): return [start + (end-start)*i/frames for i in range(1, frames+1)]
@pytest.mark.parametrize("dt,k", [(.033, 1), (.1, .4)])  # 30 and 10 pictures a second
def test_slide_is_noticed_once(dt, k): f = lambda n: max(2, round(n*k)); assert slides([0]*f(15) + path(0, 1, f(8)) + [1]*f(30), dt) == 1
def test_slide_there_and_back(): assert slides([0]*15 + path(0, 1, 6) + path(1, 0, 6) + [0]*15) == 1
def test_still_hand_never_slides(): assert slides([0]*3000, noise=.03) == 0
def test_slow_drift_is_no_slide(): assert slides([0]*15 + path(0, 3, 200) + [3]*15) == 0
def test_small_move_is_no_slide(): assert slides([0]*15 + path(0, .4, 6) + [.4]*15) == 0
def test_arriving_hand_is_no_slide(): assert slides(path(-3, 0, 12) + [0]*30) == 0
def test_steady_repeats_once_per_slide():
    s = Steady(); assert not s.steady.allow_repeat(); s.feed(*["L"]*20); assert s.steady.allow_repeat() and s.feed(*["L"]*20) == ["L", "L"]
    assert not s.steady.allow_repeat() and s.feed(*["L"]*20) == ["L", "L"]
    s.feed(*["O"]*20); assert s.steady.allow_repeat() and s.feed(*["O"]*20) == ["L", "L", "O", "O"]
def test_smooth_ignores_one_odd_frame():
    s = SmoothPrediction(lambda: 0.0); c = ["A", "B"]
    for _ in range(10): s.add(c, [.9, .1])
    p = s.add(c, [0., 1.]); assert p[0] > .7 and sum(p) == pytest.approx(1)
    for _ in range(10): p = s.add(c, [0., 1.])
    assert p[1] > .9  # but a real change gets through
@pytest.mark.parametrize("gap,fresh", [(.4, False), (.6, True)])
def test_smooth_starts_over_after_the_hand_was_away(gap, fresh):
    t = [0.0]; s = SmoothPrediction(lambda: t[0]); s.add(["A", "B"], [1., 0.]); s.hand_lost(); t[0] += gap; s.hand_lost()
    assert (s.add(["A", "B"], [0., 1.]) == [0., 1.]) == fresh
def test_smooth_starts_over_with_another_model():
    s = SmoothPrediction(lambda: 0.0); s.add(["A", "B"], [1., 0.]); assert s.add(["A", "B", "C"], [0., 0., 1.]) == [0., 0., 1.]
def test_known_wrong_labels_are_corrected(tmp_path):
    raw = pd.read_csv("data/custom_landmarks_v2.csv"); d = load_v2("data/custom_landmarks_v2.csv"); changed = raw.label != d.label
    assert changed.sum() == 421 and set(raw.label[changed]) == {"F"} and set(d.label[changed]) == {"G"} and (d.label == "F").sum() == 306
    other = tmp_path/"new.csv"; raw.assign(label="A").to_csv(other, index=False); assert set(load_v2(other).label) == {"A"}  # a new recording is left alone
def test_held_out_rows_are_together():
    import numpy as np; t = held_out(np.array(["A"]*100 + ["B"]*50)); assert t.sum() == 30 and t[40:60].all() and t[120:130].all()
def test_left_hand_is_recognised():
    d = load_v2("data/custom_landmarks_v2.csv"); x = torch.tensor(d.iloc[::9, 1:64].values, dtype=torch.float32)*torch.tensor([-1., 1, 1]).repeat(21)
    with torch.no_grad(): p = inference.isl_model(x.to(inference.device)).argmax(1).tolist()
    acc = sum(inference.actions[a] == b for a, b in zip(p, d.label[::9]))/len(p); print("left hand", acc); assert acc > .9
def _csv(tmp_path, n):
    p = tmp_path/"d.csv"; pd.DataFrame([["A"]+[0.1]*n, ["B"]+[0.2]*n]).to_csv(p, index=False); return p
@pytest.mark.parametrize("n", [63, 126])
def test_dataset_126(tmp_path, n): assert CustomLandmarkDataset(_csv(tmp_path, n))[0][0].shape == (126,)
def test_dataset_bad(tmp_path):
    with pytest.raises(ValueError): CustomLandmarkDataset(_csv(tmp_path, 50))
def test_infer_loads_current_checkpoint():
    model, classes, input_size = infer.load_model()
    assert not model.training and model(torch.zeros(1, input_size)).shape == (1, len(classes))
def test_infer_loads_63_feature_checkpoint(tmp_path):
    p = tmp_path/"old.pth"; old = SignLanguageModel(num_classes=24, input_size=63)
    torch.save({"state_dict": old.state_dict(), "classes": list("ABCDEFGHIKLMNOPQRSTUVWXY")}, p)  # no input_size, as in old checkpoints
    model, classes, input_size = infer.load_model(p)
    assert input_size == 63 and len(classes) == 24 and torch.equal(model.fc1.weight, old.fc1.weight)
def test_infer_refuses_legacy_image_cnn():
    # sign_language_model.pth holds a 28x28-image CNN (conv1, conv2, ...), not a LandmarkModel, so no input_size can make it fit
    with pytest.raises(ValueError, match="not a landmark model"): infer.load_model("models/sign_language_model.pth")
def test_infer_missing_checkpoint(tmp_path):
    with pytest.raises(FileNotFoundError): infer.load_model(tmp_path/"none.pth")
def test_infer_main_on_real_dataset(): assert infer.main(200) > .95
def test_model_accuracy_on_dataset():
    classes = inference.actions; res = {}
    for f in ("data/custom_landmarks.csv", "data/custom_landmarks_v2.csv"):
        d = CustomLandmarkDataset(f); real = load_v2(f).label.tolist(); x = torch.tensor(d.features)[:, :inference.input_size].to(inference.device)
        with torch.no_grad(): p = inference.isl_model(x).argmax(1).cpu().tolist()
        t = real; per = {}
        for a, b in zip(p, t): per.setdefault(b, []).append(classes[a] == b)
        acc = sum(classes[a] == b for a, b in zip(p, t))/len(t); res[f] = acc
        print("\nACC", f, round(acc, 4), "worst", sorted((round(sum(v)/len(v), 3), k, len(v)) for k, v in per.items())[:5])
    print("classes", classes, "input", inference.input_size)
    assert min(res.values()) > .95
