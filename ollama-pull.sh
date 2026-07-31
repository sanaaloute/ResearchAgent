#!/bin/sh
set -e
export OLLAMA_HOST=http://ollama:11434
/bin/ollama pull nomic-embed-text
