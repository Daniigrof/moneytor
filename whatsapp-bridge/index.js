'use strict';
const http = require('http');
const path = require('path');
const {
  default: makeWASocket, useMultiFileAuthState, fetchLatestBaileysVersion, DisconnectReason,
} = require('@whiskeysockets/baileys');
const qrcodeTerminal = require('qrcode-terminal');
const pino = require('pino');

const AUTH_DIR = path.join(__dirname, 'auth');
const PORT = parseInt(process.env.MONEYTOR_WHATSAPP_BRIDGE_PORT || '3300', 10);
const SHARED_SECRET = process.env.MONEYTOR_WHATSAPP_BRIDGE_TOKEN;

if (!SHARED_SECRET) {
  console.error('MONEYTOR_WHATSAPP_BRIDGE_TOKEN not set — refusing to start.');
  process.exit(1);
}

const logger = pino({ level: process.env.BRIDGE_LOG_LEVEL || 'warn' });
let sock = null, isReady = false;

async function startSock() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();
  sock = makeWASocket({ version, auth: state, logger });
  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      console.log('Scan this QR with WhatsApp > Linked Devices > Link a Device:');
      qrcodeTerminal.generate(qr, { small: true });
    }
    if (connection === 'open') { isReady = true; console.log('WhatsApp bridge connected.'); }
    if (connection === 'close') {
      isReady = false;
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = statusCode === DisconnectReason.loggedOut;
      console.log(`Connection closed (code=${statusCode}). loggedOut=${loggedOut}`);
      if (!loggedOut) startSock();
      else console.error('Logged out — delete auth/ and re-run interactively to rescan QR.');
    }
  });
}
startSock();

const server = http.createServer((req, res) => {
  if (req.headers['x-bridge-token'] !== SHARED_SECRET) {
    res.writeHead(401, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'unauthorized' }));
    return;
  }

  if (req.method === 'GET' && req.url === '/groups') {
    if (!isReady || !sock) {
      res.writeHead(503, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'whatsapp not connected' }));
      return;
    }
    sock.groupFetchAllParticipating()
      .then((groups) => {
        const list = Object.values(groups).map((g) => ({ id: g.id, name: g.subject }));
        res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: true, groups: list }));
      })
      .catch((err) => {
        res.writeHead(500, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: String(err) }));
      });
    return;
  }

  if (req.method !== 'POST' || req.url !== '/send') { res.writeHead(404).end(); return; }
  let body = '';
  req.on('data', (c) => { body += c; });
  req.on('end', async () => {
    try {
      const { to, message } = JSON.parse(body || '{}');
      if (!to || !message) {
        res.writeHead(400, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'missing to/message' }));
        return;
      }
      if (!isReady || !sock) {
        res.writeHead(503, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: 'whatsapp not connected' }));
        return;
      }
      const jid = to.includes('@') ? to : `${to}@s.whatsapp.net`;
      await sock.sendMessage(jid, { text: message });
      res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: true }));
    } catch (err) {
      res.writeHead(500, { 'Content-Type': 'application/json' }).end(JSON.stringify({ ok: false, error: String(err) }));
    }
  });
});
server.listen(PORT, '127.0.0.1', () => console.log(`WhatsApp bridge listening on http://127.0.0.1:${PORT}`));
