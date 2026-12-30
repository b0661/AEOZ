**The AI development sandbox runs the AEOZdash browser tests.** Its image brings the system
libraries and fonts of headless Chromium, so `make test-ci` also runs `make test-browser` there;
rebuild the image once with `AI_SANDBOX_REBUILD=1 ai/run.sh`.
