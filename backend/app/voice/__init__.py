"""Voice: speech-to-text and text-to-speech behind one service (docs/02 §2.6).

Server-side voice uses Sarvam AI when SARVAM_API_KEY is set. Without it the browser's own speech APIs are used by
the frontend (text goes to POST /calls/{id}/message with the browser's confidence), and typed text always works.
No telephony: audio is recorded and played in the browser.
"""
