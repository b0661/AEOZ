`scripts/agent_commit.py` checks the message file and the git identity before it stages anything,
and names what is missing instead of failing with a traceback or at the final `git commit`.
