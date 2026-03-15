# agent-kya — Publish Guide

Nimi "kya" on varattu npm:ssä. Nimet **agent-kya**, **know-your-agent** ja **agent-trust** ovat VAPAITA (tarkistettu 15.3.2026).

## npm (TypeScript)

```bash
cd packages/kya

npm login
npm publish --access public

# Tarkista
npm view agent-kya
# → https://npmjs.com/package/agent-kya
```

## PyPI (Python)

```bash
cd packages/kya-python

# Rakenna
python -m build

# Julkaise
twine upload dist/*

# Tarkista
pip install agent-kya
python -c "from kya import check; print(check)"
```

## Julkaisun jälkeen

1. Luo GitHub-repo: `github.com/AsterPay/kya` (README viittaa tänne)
2. Lisää badget READMEen:
   - `![npm](https://img.shields.io/npm/v/agent-kya)`
   - `![PyPI](https://img.shields.io/pypi/v/agent-kya)`
3. Twiittaa launch:

```text
Shipped agent-kya — Know Your Agent.

Trust score for AI agents in one line:
npm install agent-kya / pip install agent-kya

Free. Zero deps. Check any wallet before you transact.

@Asterpayment
```

4. Postaa 8004 Builders -kanavalle (Telegram)
5. Lisää submit-guideen (Glama, Smithery, awesome-lists)
