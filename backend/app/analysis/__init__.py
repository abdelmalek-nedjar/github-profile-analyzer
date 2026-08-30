# analysis layer -- the llm half of the application
#
# litellm is the client framework. llm.py is the only module that imports it.
#
# modules (PLAN.md, phases 2-4):
#     llm.py        the one place a model is called
#     tools.py      tool schemas + dispatch table
#     pipeline.py   fixed-fetch two-call chain
#     agent.py      hand-rolled tool-calling loop
#     synthesis.py  the shared final "write the analysis" call
#     prompts.py    prompt templates
