"""List the Gemini models your API key can use for text generation."""
from google import genai

import config

if not config.GOOGLE_API_KEY:
    print("No API key found. Set GOOGLE_API_KEY in backend/.env")
else:
    client = genai.Client(api_key=config.GOOGLE_API_KEY)
    print("Models that support generateContent:")
    try:
        for model in client.models.list():
            if "generateContent" in (model.supported_actions or []):
                print(f"- {model.name}")
    except Exception as e:
        print(f"Error listing models: {e}")
