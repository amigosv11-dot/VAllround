# Python Initialization for 14-3 Agent (ADK + Memory Bank)

from google.adk.sessions import VertexAiSessionService
from google.adk.memorybankservice import VertexAiMemoryBankService

# NOTE: Replace with actual IDs when instance is ready
PROJECT_ID = "vallround-training-lab1"
LOCATION = "us-central1"
MEMORY_BANK_NAME = "supply_chain_memory"
AGENT_ID = "supply-chain-agent"

# Initialize Session Service (Short-term memory)
session_service = VertexAiSessionService(
    project=PROJECT_ID,
    location=LOCATION,
)

# Initialize Memory Bank (Long-term memory)
memory_bank_service = VertexAiMemoryBankService(
    project_id=PROJECT_ID,
    location=LOCATION,
    memory_bank_name=MEMORY_BANK_NAME,
)

# Setup Agent Runner
# runner = adk.Runner(
#     agent_id=AGENT_ID,
#     project_id=PROJECT_ID,
#     location=LOCATION,
#     session_service=session_service,
#     memory_bank_service=memory_bank_service,
# )

print(f"Agent environment initialized for project: {PROJECT_ID}")
