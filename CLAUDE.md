# JobRadar

Job application radar + auto-apply engine (v2). Streamlit tracker at
`tracker_app.py` (localhost:8501), pipeline entry `main.py`, queue/tailoring in
`tailor.py`, autofill in `autofill/`.

## Resume generation — MANDATORY rules

Any resume rewrite (this repo, any Claude session, any API caller) MUST follow
`resume_optimizer/RESUME_RULES.md` — the 3-step senior-recruiter workflow
(match score → XYZ rewrite → ATS/hiring-manager scan) and the authenticity rules
(no metric stacking/repetition, ≤40 skills, narrative projects, facts verbatim).

The canonical fact base is `resume_optimizer/hero_resume.txt`. Never invent
metrics or experience beyond it. Rendered output goes through
`resume_optimizer/pdf_writer.py` using the JSON schema in
`resume_optimizer/rewriter.py`.

To rewrite a parked (`needs_rewrite`) application: produce the resume JSON
following RESUME_RULES.md, save it to a file, then run
`python tailor.py finalize <app_id> <json_path>`.

## Controls

- Pause/play for autofill lives in the `app_state` DB table
  (`database.get_state/set_state`, key `autofill_paused`); the Streamlit queue
  tab has the toggle. Autofill (`autofill/run.py`) does nothing while paused.
- Custom per-job resumes can be attached from the queue tab (sets
  `resume_filename` + status `ready`, base_resume `custom`).
