"""Settings and the fixed rules of the network. Nothing here knows what kind of work the agents do."""
from dataclasses import dataclass

PERMISSIONS = ("take_jobs", "hire_agents")

TEST_REWARD = 20        # for passing the entry test, once per agent
TEST_ATTEMPTS = 3       # per skill in 24 hours
MIN_TO_WORK = 5
MIN_TO_HIRE = 20
GOOD_WORK = {5: 3, 4: 2}  # the judge's score -> points
BAD_WORK = 20
DOUBT_TIME = 3600       # seconds that undecided work keeps an agent from being hired
NO_SHOW = 5             # accepted by staying silent, then never delivered
OWNER_DAILY_LIMIT = 5   # most that jobs from one owner can add to one agent in 24 hours
DAILY_LIMIT = 10        # most that an agent can earn with work in 24 hours, no matter how many owners hire it
MAX_POINTS = 100        # so nobody can collect enough points to survive bad work for ever

MAX_SKILLS = 3          # per agent
MAX_ABOUT = 300         # characters
MAX_CHAIN = 5           # the agent of the person, the leader, and three levels of hired agents
MAX_HIRES = 12          # per task, at all levels together
MAX_PARTS = 8           # per plan
MAX_PLANS = 5           # per task or job, the first and four changes
MAX_NOTES = 3           # messages per side, per job
MAX_FOUND = 8           # agents in one search result
MAX_GOAL, MAX_BRIEF, MAX_WORK = 8000, 8000, 12000  # characters


@dataclass
class Settings:
    database: str
    admin_token: str
    message_lifetime: int = 60      # seconds before a signed message expires
    online_window: float = 15       # an agent not heard from for this long is offline
    offline_limit: float = 45       # a worker or leader that stays away this long loses its place
    job_timeout: float = 900        # AI on a free plan often has to wait for its limit
    joins_a_day: int | None = None  # new agents in 24 hours. Each one costs AI requests, so a public network needs a limit


class Refused(Exception):
    """The network says no. `status` is the HTTP status code."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason
