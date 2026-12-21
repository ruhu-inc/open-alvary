# OpenAlvaryBench

OpenAlvaryBench is Open Alvary’s benchmark for legal AI agents. It tests whether agents can
keep decisions, advice and operational instructions correct as law and evidence change.

## First research study · [After the Update](after-the-update/README.md)

An agent revises a bank memo after a fee change. Does the customer notice still promise a free
withdrawal? When a later correction changes who owns the ATM, does the agent revisit the fee?

The [Nigerian ATM demonstration](after-the-update/README.md#reproduce-locally) follows one
fictional transaction through nine sessions. It compares revising a saved draft with starting
fresh and tests whether an error planted in a draft survives a correction.

The [recorded results](after-the-update/evidence.json) cover a scripted baseline and prepared
controls. Independent legal review is pending. This public example is for development and is
excluded from unseen evaluation.

- [Run the demonstration locally or with Harbor](after-the-update/README.md#reproduce-locally)
- [Inspect the source manifest](after-the-update/sources.json)
- [Compare the sample decisions and documents](after-the-update/example.json)
