// Моки аккаунтов (B7): «Настройки → Моё имя», «Доступ → Люди», переименование бюджета — на моках работают так же,
// как на ядре: имя человека и название бюджета хранятся в одном месте (здесь — localStorage), а /me и /access
// собираются из него на каждый запрос. Раньше /me был статичным примером, а PATCH me отвечал «На моках недоступно» —
// поэтому на моках имя «не менялось» нигде. Выдача просмотра, приглашения и отключение людей на моках по-прежнему
// недоступны (нужно ядро).
const KEY = "mock_acc_state";

export function createMockAccounts({ loadJson, ApiError, examples }) {
  let cache = null;

  async function state() {
    if (cache) return cache;
    try { const s = JSON.parse(localStorage.getItem(KEY) || "null"); if (s?.users && s?.budgets) return (cache = s); } catch {}
    const [me, access] = await Promise.all([loadJson(examples + "me.get.response.json"), loadJson(examples + "access.get.response.json")]);
    const users = {}, budgets = {};
    for (const u of access.users) users[u.id] = u.name;
    for (const b of access.budgets) budgets[b.id] = b.name;
    cache = { users, budgets, meUser: me.user.id };
    return cache;
  }
  const save = s => { cache = s; try { localStorage.setItem(KEY, JSON.stringify(s)); } catch {} };
  const fail = (field, msg) => new ApiError(422, { code: "validation_error", message: "Проверь поля.", details: { fields: { [field]: msg } } });
  const cleanName = (v, what, max = 60) => {
    const n = String(v ?? "").split(/\s+/).filter(Boolean).join(" ");
    if (!n) throw fail("name", what === "budget" ? "пустое название" : "пустое имя");
    if (n.length > max) throw fail("name", `не длиннее ${max} знаков`);
    return n;
  };

  async function me() {
    const s = await state();
    const base = await loadJson(examples + "me.get.response.json");
    const access = await loadJson(examples + "access.get.response.json");
    const ownerOf = id => access.budgets.find(b => b.id === id)?.owner?.id;
    return {
      ...base,
      user: { ...base.user, name: s.users[s.meUser] ?? base.user.name },
      budgets: base.budgets.map(b => ({ ...b, name: s.budgets[b.id] ?? b.name, owner_name: s.users[ownerOf(b.id)] ?? b.owner_name })),
    };
  }
  async function access() {
    const s = await state();
    const a = await loadJson(examples + "access.get.response.json");
    const nameOf = id => s.users[id];
    return {
      ...a,
      users: a.users.map(u => ({ ...u, name: nameOf(u.id) ?? u.name, budget: u.budget ? { ...u.budget, name: s.budgets[u.budget.id] ?? u.budget.name } : u.budget })),
      budgets: a.budgets.map(b => ({
        ...b, name: s.budgets[b.id] ?? b.name,
        owner: b.owner ? { ...b.owner, name: nameOf(b.owner.id) ?? b.owner.name } : b.owner,
        viewers: (b.viewers || []).map(v => ({ ...v, user: { ...v.user, name: nameOf(v.user.id) ?? v.user.name } })),
      })),
      invites: (a.invites || []).map(i => ({ ...i, grant_budget: i.grant_budget ? { ...i.grant_budget, name: s.budgets[i.grant_budget.id] ?? i.grant_budget.name } : i.grant_budget })),
    };
  }

  return {
    /** GET me / access / access/audit на моках; undefined — не наш адрес. */
    async get(path) {
      if (path === "me") return me();
      if (path === "access") return access();
      if (path === "access/audit") return loadJson(examples + "access.audit.response.json");
      return undefined;
    },
    /** PATCH me, PATCH access/users/{id} (имя), PATCH access/budgets/{id}; undefined — на моках недоступно. */
    async write(method, path, body) {
      if (method !== "PATCH") return undefined;
      const s = structuredClone(await state());
      let m;
      if (path === "me") {
        s.users[s.meUser] = cleanName(body?.name, "user");
        save(s); return me();
      }
      if ((m = /^access\/users\/(\d+)$/.exec(path))) {
        if (body?.disabled !== undefined) return undefined;            // отключение людей — только на ядре
        if (!(m[1] in s.users)) throw new ApiError(404, { code: "not_found", message: "Нет такого пользователя." });
        s.users[m[1]] = cleanName(body?.name, "user");
        save(s); return access();
      }
      if ((m = /^access\/budgets\/([\w-]+)$/.exec(path))) {
        if (!(m[1] in s.budgets)) throw new ApiError(404, { code: "not_found", message: "Этот бюджет недоступен.", details: { entity: "budget" } });
        s.budgets[m[1]] = cleanName(body?.name, "budget");
        save(s); return me();
      }
      return undefined;
    },
    reset() { cache = null; try { localStorage.removeItem(KEY); } catch {} },
  };
}
