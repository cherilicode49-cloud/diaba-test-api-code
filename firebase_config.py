import os
import firebase_admin
from firebase_admin import credentials

_MAIN_CERT = "diaba-2029f-firebase-adminsdk-fbsvc-66f4a2efa5.json"
_AGENT_CERT = "diaba-chat-agent-2029f-firebase-adminsdk-fbsvc-81c7c321761.json"

cred = None
if os.path.exists(_MAIN_CERT):
    cred = credentials.Certificate(_MAIN_CERT)
    try:
        firebase_admin.get_app()
    except ValueError:
        firebase_admin.initialize_app(cred)
else:
    print(f"Warning: Firebase cert '{_MAIN_CERT}' not found; push notifications disabled locally.")

agent_app = None
if os.path.exists(_AGENT_CERT):
    agent_cred = credentials.Certificate(_AGENT_CERT)
    try:
        agent_app = firebase_admin.get_app("agent_app")
    except ValueError:
        agent_app = firebase_admin.initialize_app(agent_cred, name="agent_app")
else:
    print(f"Warning: Agent Firebase cert '{_AGENT_CERT}' not found; agent push disabled locally.")