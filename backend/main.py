import os
import google.generativeai as genai
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()

# Get the API key from the environment variable
api_key = os.getenv("GOOGLE_API_KEY")

if not api_key:
    raise HTTPException(status_code=500, detail="GOOGLE_API_KEY environment variable not set")

genai.configure(api_key=api_key)

class ResearchRequest(BaseModel):
    query: str

@app.post("/research")
async def research(request: ResearchRequest):
    try:
        model = genai.GenerativeModel('gemini-1.5-flash')
        response = model.generate_content(request.query)
        return {"response": response.text}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/")
def read_root():
    return {"Hello": "World"}
