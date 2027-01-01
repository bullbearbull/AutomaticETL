/**
 * A stand-in for an AI server on this computer. It speaks as much of Ollama's
 * API as the server uses and gives the same answer every time; no model runs.
 */
import { createServer, type IncomingMessage } from 'node:http';
import type { AddressInfo } from 'node:net';

export const FULL_MODEL = 'gemma4:e2e';
export const SMALL_MODEL = 'small:e2e';

interface Chat {
  format: { properties: Record<string, { enum?: string[] }> };
}

const COLUMN_NAMES: Readonly<Record<string, string>> = { no: '번호', tch: '강사 이름', name: '수강 명단' };

/** `계약서` for a document's type, the first date for its date, a readable name for a title. */
function answer({ format }: Chat): unknown {
  const fields = format.properties;
  const choices = fields.answer?.enum;
  if (choices) return { answer: choices.includes('계약서') ? '계약서' : [...choices].sort()[0] };
  return Object.fromEntries(Object.keys(fields).map((name) => [name, COLUMN_NAMES[name] ?? '모르겠음']));
}

async function body(request: IncomingMessage): Promise<unknown> {
  const parts: Buffer[] = [];
  for await (const part of request) parts.push(part as Buffer);
  const text = Buffer.concat(parts).toString('utf-8');
  return text ? JSON.parse(text) : {};
}

const MODELS = [
  { name: FULL_MODEL, size: 3_300_000_000, details: { family: 'gemma4' } },
  { name: SMALL_MODEL, size: 600_000_000, details: { family: 'small' } },
  { name: 'far:cloud', size: 1, details: { family: 'gemma4' } },
];

/** What Ollama says at this path, or nothing where it has no such path. */
function reply(path: string, sent: unknown): object | undefined {
  switch (path) {
    case '/api/version':
      return { version: '1.0' };
    case '/api/tags':
      return { models: MODELS };
    case '/api/show':
      return { capabilities: ['completion'] };
    case '/api/chat':
      return { message: { content: JSON.stringify(answer(sent as Chat)) } };
    default:
      return undefined;
  }
}

export interface FakeOllama {
  url: string;
  close: () => Promise<void>;
}

export async function startOllama(): Promise<FakeOllama> {
  const server = createServer((request, response) => {
    void (async () => {
      const found = reply(request.url ?? '', await body(request));
      response.writeHead(found ? 200 : 404, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(found ?? {}));
    })();
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    close: () =>
      new Promise((resolve) => {
        server.close(() => resolve());
        server.closeAllConnections();
      }),
  };
}
