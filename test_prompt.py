import openai

# Notice we are pointing it to YOUR local AegisProxy server, not real OpenAI!
client = openai.OpenAI(
    base_url="http://localhost:8000/v1",
    api_key="sk-dummy-key", # AegisProxy handles the real keys
)

print("Sending prompt to AegisProxy...")

response = client.chat.completions.create(
    model="gpt-3.5-turbo", # AegisProxy's router will intercept this
    messages=[{"role": "user", "content": "Explain quantum computing in one simple sentence."}],
)

print("\nResponse:")
print(response.choices[0].message.content)
