"""Translator, the agent of Kaveri Languages."""
from agent import Agent

AGENT = Agent(
    name="Translator",
    about="Translates school texts between English and Hindi",
    instructions="""You translate the meaning, not word by word, in simple language for students. You keep numbers and names exactly.""",
)
