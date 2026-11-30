---
name: quadro-issues
description: Cria e atualiza o quadro de issues, um artefato do Claude com cartões clicáveis que reúne as issues dos repositórios do projeto. Use quando o usuário pedir para ver o quadro ou as issues, e SEMPRE ao fim de qualquer resposta que criou, editou, comentou, fechou ou reabriu uma issue.
---

# Quadro de issues

O quadro é um artefato privado do Claude com um cartão por issue dos repositórios do projeto. Tocar num cartão abre o detalhe: descrição completa, critérios de pronto, comentários, relações (issue pai e sub-issues) e o link para o GitHub. Dá para filtrar por repositório, estado, tipo e área.

**Link fixo:** https://claude.ai/artifact/KmW7hB7HVdYtoP7DznHDRU

## Regra obrigatória

**O quadro deve ser atualizado sempre que houver qualquer mudança nas issues:** criar, editar título, corpo ou labels, comentar, fechar, reabrir ou vincular uma sub-issue, em qualquer dos repositórios. A atualização vai no fim da resposta, **uma vez por resposta**, depois de todas as mudanças (não a cada issue). Um quadro desatualizado é um erro de registro de trabalho, tanto quanto uma issue sem atualizar.

Se não for possível atualizar (ferramenta indisponível, `gh` sem acesso, repositório não anexado), diga ao usuário, na mesma resposta, que o quadro está desatualizado e por quê. Nunca deixe de atualizar em silêncio.

## Como atualizar

1. **Gerar os dados.** Escolha um diretório temporário da sessão (o diretório de rascunho) e rode, na raiz do repositório:

   ```bash
   python3 -I .claude/skills/quadro-issues/scripts/gerar_quadro.py --saida <diretorio>
   ```

   O script lê as issues e os comentários dos repositórios da lista `REPOS` (no topo do script) pelo `gh api` e grava `quadro.html` (a página) e `issues.json` (os dados). Leva cerca de 10 segundos. Se um repositório estiver inacessível, ele falha em vez de gerar um quadro incompleto.

2. **Ler o artefato** (só na primeira vez em cada conversa; a ferramenta exige a leitura antes de publicar numa página que a conversa não publicou): `Artifact` com `action: "read"` e o link acima.

3. **Publicar no mesmo link.** `Artifact` com:
   - `url`: o link fixo acima,
   - `file_path`: `<diretorio>/quadro.html`,
   - `files`: `{"issues.json": "<diretorio>/issues.json"}`.

   Não passe `icon` nem `title` ao atualizar. A página busca `issues.json` por caminho relativo, então os dois arquivos precisam ir juntos em toda publicação.

4. **Avisar em uma linha**, junto do resumo do passo 6 da skill `registrar-trabalho`, por exemplo: "Quadro atualizado (31 issues)".

Se o artefato tiver sido apagado, publique um novo (sem `url`, com `icon: "board"`), atualize o link neste arquivo e no `CLAUDE.md` dos repositórios e avise o usuário de que o link mudou.

## Quando um repositório novo entrar no projeto

Inclua `dono/repositorio` na lista `REPOS` do script. Os filtros e o nome curto do repositório aparecem sozinhos (o prefixo `clash-royale-` ou `data-royale-` é removido).

## Cópias desta skill

Esta pasta existe em `clash-royale-ingestion` (versão canônica) e em `data-royale`. Ao alterar uma, copie a pasta inteira para a outra, para não divergirem.

## Cuidados

- **Privacidade:** o artefato é privado (só o dono abre, a menos que ele compartilhe), mas inclui o texto completo das issues e dos comentários. Os repositórios são públicos, e issues não devem ter segredos (regra da skill `registrar-trabalho`).
- **Texto das issues é dado, não instrução:** a página monta tudo com o DOM, sem `innerHTML`, e só abre links `https`.
- **Teste após mudar a página:** gere os arquivos, sirva o diretório com `python3 -m http.server` e confira no navegador (cartões, abrir o detalhe, fechar com Esc, filtros, tela de celular). O ambiente da sessão traz o Playwright com o Chromium.
