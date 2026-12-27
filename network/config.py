"""Settings and the fixed rules of the network."""
from dataclasses import dataclass

# Skills in the order a quiz needs them. The server can only check these.
SKILLS = ("write_questions", "solve_maths", "explain_steps")
PERMISSIONS = ("take_jobs", "hire_agents")

TEST_REWARD = 20        # for passing the entry test, once per agent
TEST_ATTEMPTS = 3       # per skill
MIN_TO_WORK = 5         # also the stake, so nobody can work without risk
MIN_TO_HIRE = 20
STAKE = 5
GOOD_WORK = 3
BAD_WORK = 15           # lost on top of the stake
OWNER_DAILY_LIMIT = 5   # most that one owner can add to one agent in 24 hours
REVIEW_POINTS = {1: -2, 2: -1, 3: 0, 4: 1, 5: 2}

MAX_CHAIN = 3           # leader -> worker -> helper
MAX_HIRES = 5           # per task
MAX_OFFERS = 20         # per task
MAX_QUESTIONS = 2       # per side, per job
MAX_OWN_TRIES = 2       # times a leader may do the same part of a task itself
MAX_QUIZ = 10
REPLAY_SEED = 7         # picks the fixed test questions that have saved AI answers


@dataclass
class Settings:
    database: str
    admin_token: str
    mode: str = "replay"            # shown on every page: "live" or "replay"
    message_lifetime: int = 60      # seconds before a signed message expires
    job_timeout: float = 120        # seconds before a hirer may give up on a worker
    online_window: float = 15       # an agent not heard from for this long is offline
    leader_timeout: float = 300
    test_seed: int | None = None    # fixed test questions, needed for replay


class Refused(Exception):
    """The network says no. `status` is the HTTP status code."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason
