// One prompt in on stdin, one reply out on stdout, through Manus's built-in
// LLM proxy. Used by band_factory/planner_llm.py:manus_complete() so a factory
// seat can use a frontier coding model without owning an API key.
//
//   echo "prompt" | manus-node tools/manus_llm.mjs gpt-6-sol low 3000
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'

const { LlmClient, messageText } = await import(
  pathToFileURL('/home/ubuntu/skills/builtin-llm-models/lib/llm.mjs').href
)

const model = process.argv[2] || 'gpt-6-sol'
const effort = process.argv[3] || 'low'
const maxTokens = Number(process.argv[4] || 3000)

const prompt = readFileSync(0, 'utf8')
const llm = new LlmClient({ timeoutMs: 240000, maxRetries: 2 })
const resp = await llm.chat({
  model,
  messages: [{ role: 'user', content: prompt }],
  max_completion_tokens: maxTokens,
  reasoning: { effort },
})
process.stdout.write(messageText(resp) ?? '')
