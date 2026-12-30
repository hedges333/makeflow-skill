"""Positive fixture: hardcoded AI provider API keys and unvalidated tool execution sinks."""

import subprocess

OPENAI_API_KEY = "sk-test-dummy-token-000000000000"


def run_unsafe_agent(client, user_prompt: str, tool_call) -> None:
  """Intentionally triggers hardcoded API key and unvalidated execution sink rules."""
  completion = client.chat.completions.create(
      model="gpt-4o-mini",
      messages=[{"role": "user", "content": user_prompt}],
  )
  generated_code = completion.choices[0].message.content
  exec(generated_code)
  shell_cmd = tool_call.arguments["command"]
  subprocess.run(shell_cmd, shell=True, check=False)
