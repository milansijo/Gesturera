import math
import time

SMOOTHING = 0.2  # weight of the newest frame in the running average

# The same rules as handlePrediction and markHandSeen in frontend/src/pages/Workspace.jsx,
# so that the saved predictions are the letters the user sees. Keep them in step.
STEADY_THRESHOLD = 8        # identical predictions in a row that make a sign stable
COOLDOWN_SECONDS = 0.4      # minimum time between two signs
STREAK_RESET_SECONDS = 0.5  # no hand for this long restarts the streak
REPEAT_RESET_SECONDS = 0.7  # no hand for this long allows the same sign again

# A quick slide of the hand repeats the sign, as in ASL fingerspelling. Distances are in palm lengths.
SLIDE_DISTANCE = 0.6
SLIDE_SECONDS = 0.5   # the distance must be covered in this time, so slow drifting doesn't count
REST_DISTANCE = 0.12
REST_SECONDS = 0.15   # staying within REST_DISTANCE for this long is resting


class SmoothPrediction:
    """Running average of the model's answers, so that one odd frame can't change the sign."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._classes = None
        self._average = None
        self._absent_since = None

    def hand_lost(self):
        if self._absent_since is None:
            self._absent_since = self._clock()

    def add(self, classes, probabilities):
        """Take the next frame's probabilities. Returns the averaged ones."""
        away = self._absent_since is not None and self._clock() - self._absent_since >= STREAK_RESET_SECONDS
        self._absent_since = None
        if away or classes != self._classes:  # the classes change when the model is replaced
            self._classes, self._average = classes, probabilities
        else:
            self._average = [a + SMOOTHING * (p - a) for a, p in zip(self._average, probabilities)]
        return self._average


class Slide:
    """Notices when a resting hand quickly moves to another place and rests again."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.restart()

    def restart(self):
        """Forget the past: the hand has to rest before a slide can begin."""
        self._path = []  # (time, x, y) of the last SLIDE_SECONDS
        self._state = "arriving"

    def finished(self, landmarks):
        """Take the next frame's 63 raw values. Returns True once at the end of a slide."""
        def point(i):
            return landmarks[3 * i], landmarks[3 * i + 1] * 0.75  # the pictures are 4:3

        palm = [point(i) for i in (0, 5, 9, 13, 17)]
        size = max(math.dist(palm[0], palm[2]), math.dist(palm[1], palm[4]))
        if size < 1e-6:
            return False
        now = self._clock()
        here = sum(x for x, _ in palm) / 5, sum(y for _, y in palm) / 5
        self._path = [p for p in self._path if now - p[0] <= SLIDE_SECONDS] + [(now, *here)]

        resting = now - self._path[0][0] >= REST_SECONDS and all(
            math.dist(here, p[1:]) <= REST_DISTANCE * size
            for p in self._path[:-1] if now - p[0] <= REST_SECONDS + 0.05
        )
        if self._state == "resting":
            if any(math.dist(here, p[1:]) >= SLIDE_DISTANCE * size for p in self._path):
                self._state = "sliding"
        elif resting:
            slid = self._state == "sliding"
            self._path = self._path[-1:]
            self._state = "resting"
            return slid
        return False


class SteadySign:
    """Decides which predictions of one connection count as a stable sign."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._sign = None
        self._count = 0
        self._last_sign = None
        self._last_time = float("-inf")
        self._repeating = None   # the sign that a slide has allowed again
        self._repeated = False   # whether the last sign was already repeated by a slide
        self._absent_since = None

    def hand_lost(self):
        if self._absent_since is None:
            self._absent_since = self._clock()

    def unsure(self):
        """A hand is visible but its sign isn't clear."""
        self._hand_seen(self._clock())
        self._sign, self._count = None, 0

    def _hand_seen(self, now):
        if self._absent_since is not None:
            absent = now - self._absent_since
            self._absent_since = None
            if absent >= STREAK_RESET_SECONDS:
                self._sign, self._count = None, 0
            if absent >= REPEAT_RESET_SECONDS:
                self._last_sign = None
                self._repeated = False

    def allow_repeat(self):
        """
        The hand slid. Returns whether this lets the last sign count again: only once,
        because no word has three equal letters and the hand usually moves back afterwards.
        """
        if self._last_sign is None or self._repeated:
            return False
        self._repeating, self._last_sign = self._last_sign, None
        return True

    def predicted(self, sign):
        """Take the next prediction. Returns True if the sign has now become stable."""
        now = self._clock()
        self._hand_seen(now)
        self._count = self._count + 1 if sign == self._sign else 1
        self._sign = sign

        if self._count < STEADY_THRESHOLD or sign == self._last_sign or now - self._last_time < COOLDOWN_SECONDS:
            return False
        self._repeated = sign == self._repeating
        self._repeating = None
        self._last_sign = sign
        self._last_time = now
        self._count = 0
        return True
