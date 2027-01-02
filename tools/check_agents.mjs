// 진짜 에이전트가 이 컴퓨터에서 `npx automatics`의 도구를 쓰는지 본다.
//
//     node tools/check_agents.mjs npm-dist
//
// PATH에 `claude`, `codex`, `hermes`가 있어야 한다. 빈 홈 폴더를 만들어 이 컴퓨터의 설정은
// 건드리지 않는다. 모델은 표 목록을 한 번 부르는 흉내이므로 로그인도 키도 필요 없다. 에이전트마다
// 사용자가 하듯 `npx automatics agent connect`로 연결하고, 표 목록이 모델에게 갔는지 본 뒤 끊는다.
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { WINDOWS, fail, openRegistry, run } from './npm_registry.mjs';

const SAMPLE = path.join(import.meta.dirname, '../frontend/public/samples/orders.csv');
const TOOL = 'list_tables';
const TABLE = /"name":"orders"/;
const MODEL = 'check-model';
// 윈도우에서는 명령을 셸로 켜므로 빈칸이 없는 말로 묻는다.
const QUESTION = 'tables?';

/** Anthropic 방식(Claude Code, Hermes)의 답. */
function messagesReply(asked) {
  const tool = asked.tools?.find(({ name }) => name.endsWith(TOOL));
  const results = asked.messages
    .flatMap(({ content }) => (Array.isArray(content) ? content : []))
    .filter(({ type }) => type === 'tool_result');
  const calls = tool && results.length === 0;
  const block = calls
    ? { type: 'tool_use', id: 'call_1', name: tool.name, input: {} }
    : { type: 'text', text: 'ok' };
  const message = {
    id: 'msg_1',
    type: 'message',
    role: 'assistant',
    model: MODEL,
    content: [block],
    stop_reason: calls ? 'tool_use' : 'end_turn',
    stop_sequence: null,
    usage: { input_tokens: 1, output_tokens: 1 },
  };
  const empty = calls ? { ...block, input: {} } : { type: 'text', text: '' };
  const delta = calls
    ? { type: 'input_json_delta', partial_json: '{}' }
    : { type: 'text_delta', text: 'ok' };
  const events = [
    { type: 'message_start', message: { ...message, content: [], stop_reason: null } },
    { type: 'content_block_start', index: 0, content_block: empty },
    { type: 'content_block_delta', index: 0, delta },
    { type: 'content_block_stop', index: 0 },
    {
      type: 'message_delta',
      delta: { stop_reason: message.stop_reason, stop_sequence: null },
      usage: { output_tokens: 1 },
    },
    { type: 'message_stop' },
  ];
  return { results, message, events };
}

/** OpenAI Responses 방식(Codex)의 답. */
function responsesReply(asked) {
  const space = asked.tools?.find(({ tools }) => tools?.some(({ name }) => name === TOOL));
  const results = asked.input.filter(({ type }) => type === 'function_call_output');
  const item =
    space && results.length === 0
      ? { type: 'function_call', call_id: 'call_1', namespace: space.name, name: TOOL, arguments: '{}' }
      : { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'ok' }] };
  const usage = { input_tokens: 1, output_tokens: 1, total_tokens: 2 };
  const events = [
    { type: 'response.created', response: { id: 'r1' } },
    { type: 'response.output_item.done', output_index: 0, item: { id: 'i1', ...item } },
    { type: 'response.completed', response: { id: 'r1', usage } },
  ];
  return { results, message: {}, events };
}

/** 표 목록을 한 번 부르고 끝내는 모델 흉내. 받은 도구의 결과를 `seen`에 모은다. */
async function openModel() {
  const seen = [];
  const server = createServer(async (request, response) => {
    let body = '';
    for await (const piece of request.setEncoding('utf8')) body += piece;
    const place = request.url.split('?', 1)[0];
    const isMessages = place === '/v1/messages';
    if (request.method !== 'POST' || !(isMessages || place === '/v1/responses')) {
      response.setHeader('content-type', 'application/json');
      response.end('{"data": [], "models": []}');
      return;
    }
    const asked = JSON.parse(body);
    const { results, message, events } = isMessages ? messagesReply(asked) : responsesReply(asked);
    seen.push(...results);
    if (!asked.stream) {
      response.setHeader('content-type', 'application/json');
      response.end(JSON.stringify(message));
      return;
    }
    response.setHeader('content-type', 'text/event-stream');
    for (const event of events) {
      response.write(`event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
    }
    response.end();
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return { seen, url: `http://127.0.0.1:${server.address().port}`, close: () => server.close() };
}

/** 빈 홈 폴더. 에이전트는 환경변수를 거의 넘겨주지 않아 npm의 설정도 여기에 적는다. */
function makeHome(work, registry, model) {
  const home = path.join(work, 'home');
  const local = WINDOWS ? path.join(home, 'AppData', 'Local') : home;
  const hermes = path.join(local, WINDOWS ? 'hermes' : '.hermes');
  const files = {
    [path.join(home, '.npmrc')]: [
      `registry=${registry.url}`,
      `cache=${path.join(work, 'cache')}`,
      'update-notifier=false',
      'audit=false',
      'fund=false',
    ],
    [path.join(home, '.codex', 'config.toml')]: [
      `model = "${MODEL}"`,
      'model_provider = "check"',
      '[model_providers.check]',
      'name = "check"',
      `base_url = "${model.url}/v1"`,
      'wire_api = "responses"',
    ],
    [path.join(hermes, 'config.yaml')]: [
      'model:',
      `  default: ${MODEL}`,
      '  provider: custom',
      `  base_url: ${model.url}`,
      '  api_mode: anthropic_messages',
      '  api_key: none',
      // Hermes는 늦게 켜지는 서버를 1.5초만 기다린다.
      'mcp_discovery_timeout: 60',
    ],
  };
  for (const [file, lines] of Object.entries(files)) {
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, `${lines.join('\n')}\n`);
  }
  const folder = path.join(home, 'Automatics', '자료');
  mkdirSync(folder, { recursive: true });
  copyFileSync(SAMPLE, path.join(folder, 'orders.csv'));
  const env = {
    ...process.env,
    HOME: home,
    USERPROFILE: home,
    APPDATA: path.join(home, 'AppData', 'Roaming'),
    LOCALAPPDATA: path.join(home, 'AppData', 'Local'),
    XDG_CONFIG_HOME: path.join(home, '.config'),
    PYTHONUTF8: '1',
    ANTHROPIC_BASE_URL: model.url,
    ANTHROPIC_API_KEY: 'none',
    ENABLE_TOOL_SEARCH: 'false',
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: '1',
    // 한 번만 묻는 `claude -p`는 늦게 켜지는 서버를 기다리지 않아, 느린 컴퓨터에서도 기다리게 한다.
    MCP_CONNECTION_NONBLOCKING: '0',
    MCP_CONNECT_TIMEOUT_MS: '60000',
    NO_PROXY: '127.0.0.1',
    no_proxy: '127.0.0.1',
  };
  // 이 스크립트가 에이전트나 npm 안에서 돌 때 물려받은 것.
  for (const name of Object.keys(env)) {
    if (/^(AUTOETL_|npm_|CLAUDE_CODE_(?!DISABLE)|CLAUDECODE|CODEX_|HERMES_)/i.test(name)) delete env[name];
  }
  // Codex는 윈도우에서 위의 환경변수가 아니라 로그인한 사용자의 홈 폴더를 쓴다.
  env.CODEX_HOME = path.join(home, '.codex');
  return { home, env };
}

// 한 번만 묻는 `codex exec`도 꼭 있어야 한다고 적은 서버만 켜질 때까지 기다린다.
const CODEX_WAITS = ['required=true', 'startup_timeout_sec=60'].flatMap((option) => [
  '-c',
  `mcp_servers.automatics.${option}`,
]);

const ASK = {
  'claude-code': ['claude', '-p', QUESTION, '--allowedTools', 'mcp__automatics'],
  codex: ['codex', 'exec', ...CODEX_WAITS, '--skip-git-repo-check', QUESTION],
  hermes: ['hermes', 'chat', '-Q', '--max-turns', '3', '-q', QUESTION],
};

async function check(folder) {
  const registry = await openRegistry(folder);
  const model = await openModel();
  const work = mkdtempSync(path.join(tmpdir(), 'automatics-agents-'));
  try {
    const { home, env } = makeHome(work, registry, model);
    const shell = (command, ...args) => run(command, args, { env, cwd: home, shell: WINDOWS });
    const automatics = (...args) => shell('npm', 'exec', '--yes', '--', 'automatics', ...args);

    await automatics('folder', 'sync');
    for (const [agent, [command, ...args]] of Object.entries(ASK)) {
      console.log((await automatics('agent', 'connect', agent)).trim());
      model.seen.length = 0;
      const said = await shell(command, ...args);
      const got = JSON.stringify(model.seen).replaceAll(String.raw`\"`, '"').replaceAll('\\', '');
      if (!TABLE.test(got)) fail(`${agent}가 표 목록을 받지 못했다: ${got}\n${said}`);
      // 정말 빠졌는지 다시 읽어 보고, 남아 있으면 오류로 끝나는 명령이다.
      await automatics('agent', 'disconnect', agent);
      console.log(`${agent}: ${process.platform}-${process.arch}에서 표 목록을 읽었다.`);
    }
  } finally {
    registry.close();
    model.close();
    rmSync(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 1000 });
  }
}

await check(path.resolve(process.argv[2] ?? 'npm-dist'));
