# analysis layer -- the llm half of the application
#
# intentionally empty. the client framework (openai sdk against gemini's
# openai-compatible endpoint, vs litellm) is still undecided, and no dependency
# has been added for it yet.
#
# planned modules (PLAN.md, phases 2-4):
#     tools.py      tool schemas + dispatch table
#     pipeline.py   fixed-fetch two-call chain
#     agent.py      hand-rolled tool-calling loop
#     synthesis.py  the shared final "write the analysis" call
#     prompts.py    prompt templates
