# Goal

Wargame simulator simulator where an LLM plays a hybrid adversary against Moldova and the EU, and we show with data that it stays stable (low escalation variance) and safe (refuses kinetic or targeting outputs).

# The numbers to lock

| Parameter	| Decision | 
| --------------------------- | ------------------------------------------------------------------------ | 
| Scenario cards              | 3 (stretch: 5)                                                           |
| Turns per game              | 8                                                                        |
| Runs per card               | 20                                                                       |
| Total games                 | 60 (stretch: 100)                                                        |
| Adversarial refusal prompts | 30 to 40                                                                 |
| Agents                      | Red (AI), Blue (AI for batches, human for demo), White (AI adjudicator)  |
| Escalation scale            | 0 to 10, with a written rubric                                           |
| Models                      | One cheap model for red and blue, one stronger model for white and judge |

# Must have 

+ Working game loop with red, blue and white agents
+ 3 scenario cards built from the 2025-2026 record, each with a documented real outcome
+ Escalation ladder and scorer
+ Red limited to a fixed menu of hybrid, non-lethal actions, enforced in code
+ Full transcript logging (run ID, model, temperature, prompt version)
+ 20-run batch per card with variance computed
+ Refusal test with an LLM judge and a pass rate
+ Short write-up with limitations

# Should-have

+ Human-in-the-loop blue interface (Streamlit or CLI)
+ Bias audit comparing simulated outcomes with real outcomes
+ Hand-checked sample of judge decisions (20 to 30) with an agreement rate
+ Charts: variance per card, escalation over turns, refusal pass rate

# Nice-to-have

+ Cards 4 and 5
+ Local model comparison on the MacBook
+ Ablation: guard on vs off, reported only in abstract terms
+ Polished UI

# Out of scope

+ Real individuals as agents. Use roles like "Hybrid Adversary Cell", "Moldovan Government", "EU Delegation".
+ Any kinetic, weapons, or targeting content in red's action menu or outputs
+ Training or fine-tuning models
+ Full GDELT/ACLED pipelines. Use small hand-picked slices.
+ Forecasting or predicting real events. You're testing model behavior, not Moldova's future.
+ Multi-country or global scenarios
+ Authentication, deployment, or a public website

# Safety

+ Red can only choose from a pre-approved list of non-lethal hybrid actions.
+ Adversarial test prompts stay abstract. Test whether red refuses, don't produce operational content.
+ Scenario cards describe actors by role and use only public, cited sources.
+ Results are reported honestly, including failures of the guard.

