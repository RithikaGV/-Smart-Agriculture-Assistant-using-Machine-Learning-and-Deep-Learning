# Gemini disease screening

1. Create an API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Copy `.env.example` to `.env` inside `Backend` and set `GEMINI_API_KEY` there. Keep `.env` private; it is ignored by Git.
3. Start the backend from the `Backend` directory. It defaults to the stable `gemini-3.8-flash` model; set `GEMINI_MODEL` in `.env` to override it.
4. Refresh the frontend and use the Disease Detection page. Both uploads and direct image URLs use Gemini.

The browser never receives the API key. Selected images are sent from the backend to Google's Gemini API. The returned confidence is Gemini's estimate, not a calibrated probability or a confirmed plant pathology diagnosis. Check current Gemini API access, quota, and billing for the Google account/project.