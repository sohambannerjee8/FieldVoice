"""Update the EXISTING registered Agent Runtime resource in place (same resource name, same fv-adapter
identity), so the Gemini Enterprise registration keeps pointing at it. No new engine is created."""
import os
import sys
from pathlib import Path

import cloudpickle
import vertexai
from vertexai import agent_engines
from vertexai.preview import reasoning_engines

sys.path.insert(0, str(Path(__file__).parent))
import agent as agent_module  # noqa: E402

RESOURCE = os.environ["REASONING_ENGINE"]  # projects/<number>/locations/<region>/reasoningEngines/<id>
BACKEND = "https://fieldvoice-683025029361.asia-south1.run.app"
cloudpickle.register_pickle_by_value(agent_module)
vertexai.init(project="fieldvoice-agentforge", location="asia-south1",
              staging_bucket="gs://fieldvoice-agentforge-agentstaging-asia-south1")
app = reasoning_engines.AdkApp(agent=agent_module.root_agent, enable_tracing=False)
remote = agent_engines.update(
    resource_name=RESOURCE, agent_engine=app,
    requirements=["google-cloud-aiplatform[adk,agent_engines]>=1.80", "google-adk==2.15.1", "requests==2.*",
                  "google-auth==2.*"],
    env_vars={"FV_BACKEND_BASE": BACKEND, "INTERNAL_AUDIENCE": BACKEND, "ADAPTER_MODEL": "gemini-3.8-flash",
              "GOOGLE_GENAI_USE_VERTEXAI": "TRUE", "GOOGLE_CLOUD_LOCATION": "global"},
    service_account=f"fv-adapter@fieldvoice-agentforge.iam.gserviceaccount.com")
print("UPDATED", remote.resource_name, os.environ.get("NOTE", ""))
