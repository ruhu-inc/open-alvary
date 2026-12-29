"""The legal assistant behind /ask: finds the provisions, checks them for later changes, writes the answer.

``research`` finds the passages, ``changes`` checks every one for later laws, ``answer`` runs the whole
question as a stream of events, ``library`` reads the published texts and ``model`` talks to the AI
provider. Off unless ALVARY_ASK=1. No question or answer is written to a log or a database.
"""
