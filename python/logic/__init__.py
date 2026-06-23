"""macOS-native + MIDI integration core for logic-pro-mcp.

The TypeScript MCP layer is thin orchestration; everything that touches MIDI
bytes or macOS internals lives here so it can be tested standalone (cli.py)
without the MCP protocol in the loop.
"""
