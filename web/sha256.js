/* SHA-256（純 JS，不依賴 crypto.subtle，所以 file:// 與舊瀏覽器也能用）＋ 稽核 hash chain 驗證。
 * 規則與 engine/audit_chain.py 相同：
 *   record = {id, seq, case_id, task_type, type, level_before, level_after, note, prev_hash}
 *   canonical = key 依字母排序、不加空白的 JSON；hash = SHA-256(UTF-8)，小寫十六進位；第一筆 prev_hash = 64 個 0
 * 瀏覽器載入後為 window.AuditChain；node 可用 require() 測試。 */
(function (root) {
  "use strict";

  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);

  function sha256(str) {
    const msg = new TextEncoder().encode(str);
    const len = msg.length;
    const nBlocks = ((len + 9 + 63) >> 6);
    const buf = new Uint8Array(nBlocks * 64);
    buf.set(msg);
    buf[len] = 0x80;
    const view = new DataView(buf.buffer);
    view.setUint32(buf.length - 8, Math.floor(len / 0x20000000));
    view.setUint32(buf.length - 4, (len << 3) >>> 0);

    const H = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                               0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
    const W = new Uint32Array(64);
    const rotr = (x, n) => (x >>> n) | (x << (32 - n));
    for (let b = 0; b < nBlocks; b++) {
      for (let i = 0; i < 16; i++) W[i] = view.getUint32(b * 64 + i * 4);
      for (let i = 16; i < 64; i++) {
        const s0 = rotr(W[i - 15], 7) ^ rotr(W[i - 15], 18) ^ (W[i - 15] >>> 3);
        const s1 = rotr(W[i - 2], 17) ^ rotr(W[i - 2], 19) ^ (W[i - 2] >>> 10);
        W[i] = (W[i - 16] + s0 + W[i - 7] + s1) >>> 0;
      }
      let [a, b2, c, d, e, f, g, h] = H;
      for (let i = 0; i < 64; i++) {
        const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        const ch = (e & f) ^ (~e & g);
        const t1 = (h + S1 + ch + K[i] + W[i]) >>> 0;
        const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        const maj = (a & b2) ^ (a & c) ^ (b2 & c);
        const t2 = (S0 + maj) >>> 0;
        h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b2; b2 = a; a = (t1 + t2) >>> 0;
      }
      H[0] += a; H[1] += b2; H[2] += c; H[3] += d; H[4] += e; H[5] += f; H[6] += g; H[7] += h;
    }
    return Array.from(H, (x) => x.toString(16).padStart(8, "0")).join("");
  }

  const GENESIS = "0".repeat(64);

  /* key 依字母排序的 JSON（值只有字串與整數），與 Python json.dumps(sort_keys=True, separators=(",", ":")) 相同 */
  function canonical(rec) {
    return "{" + Object.keys(rec).sort().map((k) => JSON.stringify(k) + ":" + JSON.stringify(rec[k])).join(",") + "}";
  }

  /* ev: {id, seq, caseId, task, type, from, to, note, prevHash, hash}（web/build_data.py 的事件格式） */
  function record(ev, prevHash) {
    return { id: ev.id, seq: ev.seq, case_id: ev.caseId, task_type: ev.task, type: ev.type,
             level_before: ev.from, level_after: ev.to, note: ev.note, prev_hash: prevHash };
  }

  /* 回傳 {ok, count, brokenAt, reason, rows:[{id, ok, computed}]}；brokenAt 之後的事件全部視為不可信 */
  function verify(events) {
    let prev = GENESIS, brokenAt = null, reason = "";
    const rows = events.map((ev) => {
      const computed = sha256(canonical(record(ev, prev)));
      let ok = brokenAt === null;
      if (ok && ev.prevHash !== prev) { ok = false; reason = "prev_hash 與前一筆的 hash 不符"; }
      else if (ok && computed !== ev.hash) { ok = false; reason = "內容與 hash 不符（紀錄被改過）"; }
      if (!ok && brokenAt === null) brokenAt = ev.id;
      prev = ev.hash || computed;
      return { id: ev.id, ok, computed };
    });
    return { ok: brokenAt === null, count: events.length, brokenAt, reason, rows,
             head: events.length ? events[events.length - 1].hash : GENESIS };
  }

  const api = { sha256, canonical, record, verify, GENESIS };
  root.AuditChain = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
