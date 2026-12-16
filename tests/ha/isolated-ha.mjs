/** Native test credentials and HTTP helpers for a known disposable HA target. */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { setTimeout as delay } from "node:timers/promises";

/** Verify the exact phase label, private volume and loopback binding before access. */
export function isolatedHA(name, phase, port) {
  const origin = "http://127.0.0.1:" + port;
  /** Restrict Docker operations to this script's known isolated target. */
  function docker(...args) {
    const command = spawnSync("docker", args, { encoding: "utf8", timeout: 60000 });
    assert.equal(command.status, 0, command.stderr || "Docker test command failed");
    return (command.stdout + (args[0] === "logs" ? command.stderr : "")).trim();
  }

  /** Wait for ready state without failing on normal startup transients. */
  async function waitFor(check, description, attempts = 55) {
    for (let i = 0; i < attempts; i += 1) {
      try { if (await check()) return; } catch { /* Retry startup races. */ }
      await delay(500);
    }
    throw new Error("Timed out: " + description);
  }

  /** Request HA JSON while keeping test credentials out of logs. */
  async function http(path, { method = "GET", body, token } = {}) {
    const headers = {};
    if (token) headers.Authorization = "Bearer " + token;
    if (body && !(body instanceof URLSearchParams)) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    const reply = await fetch(origin + path, { method, body, headers, signal: AbortSignal.timeout(15000) });
    assert.ok(reply.ok, `${method} ${path}: ${reply.status}`);
    return reply.json();
  }

  /** Exchange an onboarding/login code using the native HA token API. */
  function exchange(code) {
    return http("/auth/token", { method: "POST", body: new URLSearchParams({
      grant_type: "authorization_code", client_id: origin + "/", code,
    }) });
  }

  /** Open the disposable user's native password login flow. */
  async function login(username, password) {
    const flow = await http("/auth/login_flow", { method: "POST", body: {
      client_id: origin + "/", redirect_uri: origin + "/", handler: ["homeassistant", null],
    } });
    const result = await http("/auth/login_flow/" + flow.flow_id, { method: "POST", body: {
      client_id: origin + "/", username, password,
    } });
    assert.equal(result.type, "create_entry");
    return (await exchange(result.result)).access_token;
  }

  /** Authenticate the native WS and match one reply per command ID. */
  async function socket(token) {
    const channel = new WebSocket(origin.replace("http:", "ws:") + "/api/websocket");
    let id = 0;
    function next(predicate) {
      return new Promise((resolve, reject) => {
        function receive(event) {
          const message = JSON.parse(event.data);
          if (!predicate(message)) return;
          clearTimeout(timeout);
          channel.removeEventListener("message", receive);
          resolve(message);
        }
        const timeout = setTimeout(() => {
          channel.removeEventListener("message", receive);
          reject(new Error("Isolated HA WebSocket response timeout"));
        }, 20000);
        channel.addEventListener("message", receive);
      });
    }
    const greeting = await next(({type}) => type === "auth_required");
    assert.equal(greeting.ha_version, "2026.11.1");
    const auth = next(({type}) => type === "auth_ok" || type === "auth_invalid");
    channel.send(JSON.stringify({type: "auth", access_token: token}));
    assert.equal((await auth).type, "auth_ok");
    const raw = async (type, fields = {}) => {
      const request = ++id;
      const received = next((message) => message.id === request);
      channel.send(JSON.stringify({type, id: request, ...fields}));
      return received;
    };
    return {
      raw,
      async send(type, fields) {
        const reply = await raw(type, fields);
        assert.ok(reply.success, `${type}: ${reply.error?.code}`);
        return reply.result;
      },
      close: () => channel.close(),
    };
  }
  const [target] = JSON.parse(docker("inspect", name));
  assert.equal(target.Config.Labels["sonoff.hub.phase"], phase);
  assert.equal(target.Config.Labels["io.hass.version"], "2026.11.1");
  assert.deepEqual(target.HostConfig.PortBindings["8123/tcp"], [{HostIp: "127.0.0.1", HostPort: String(port)}]);
  assert.equal(target.Mounts.length, 1);
  assert.equal(target.Mounts[0].Name, name);
  assert.equal(target.Mounts[0].Destination, "/config");
  return {origin, docker, http, socket, exchange, login, waitFor};
}
