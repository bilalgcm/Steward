"""The agent loop in the terminal. Bilal writes this.

Port the loop from the course agent's chat.py, with two changes:
1. Keep the message history in a list in this file. Do not use previous_response_id.
2. Put the model call behind one function, so the provider can be swapped later.

Done for the first session: one question is answered correctly from the demo vault,
with the tool call visible in the terminal.
"""
