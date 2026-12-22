from openai import OpenAI

client = OpenAI()

response = client.responses.input_tokens.count(
    model="gpt-6.2-astra", input="Tell me a joke."
)
print(response.input_tokens)