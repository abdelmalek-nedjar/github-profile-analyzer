"""Analysis layer -- the LLM half of the application.

Intentionally empty. The client framework (`openai` SDK against Gemini's
OpenAI-compatible endpoint, vs. `litellm`) is still undecided, and no
dependency has been added for it yet.

Planned modules (PLAN.md, Phases 2-4):
    tools.py      tool schemas + dispatch table
    pipeline.py   fixed-fetch two-call chain
    agent.py      hand-rolled tool-calling loop
    synthesis.py  the shared final "write the analysis" call
    prompts.py    prompt templates
"""
