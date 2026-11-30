---
name: registrar-trabalho
description: Registra no GitHub Issues todo trabalho novo do projeto (feature, bug, task, mudança de schema ou infra). Use ao começar, ao commitar e ao concluir qualquer trabalho, e sempre que surgir um problema ou ideia nova durante uma tarefa.
---

# Registrar trabalho no GitHub Issues

O backlog deste projeto vive em https://github.com/rocha-carvalhaes/clash-royale-ingestion/issues. O agente é o responsável por mantê-lo atualizado. Trabalho sem issue não existe para o projeto.

## Ferramentas

Dono e repositório: `rocha-carvalhaes` / `clash-royale-ingestion` (abaixo, `R` = `repos/rocha-carvalhaes/clash-royale-ingestion`).

**Use `gh api` (REST).** Em sessões na nuvem, as ferramentas `mcp__github__*` foram retiradas e o GraphQL é recusado, então `gh issue ...`, `gh label list` e similares falham. Se o servidor MCP do GitHub estiver disponível (por exemplo, no VS Code com o `.mcp.json` da #3), pode usá-lo no lugar. Corpos de issue e comentários vão em arquivo (`-F body=@arquivo.md`), de preferência no diretório temporário da sessão.

| Ação | Comando |
|---|---|
| Listar abertas | `gh api 'R/issues?state=open&per_page=100' --jq '.[] \| select(.pull_request\|not) \| "#\(.number) [\(.type.name)] \(.title)"'` |
| Ler uma issue | `gh api R/issues/N` |
| Criar | `gh api R/issues -X POST -f title='...' -F body=@arq.md -f type=Task -f 'labels[]=area:infra'` (o JSON devolvido traz `number` e `id`) |
| Comentar | `gh api R/issues/N/comments -X POST -F body=@arq.md` |
| Editar corpo ou título | `gh api R/issues/N -X PATCH -F body=@arq.md -f title='...'` |
| Fechar | `gh api R/issues/N -X PATCH -f state=closed -f state_reason=completed` (ou `not_planned`) |
| Sub-issue | `gh api R/issues/PAI/sub_issues -X POST -F sub_issue_id=ID_DA_FILHA` (o `id` vem do JSON da criação, não é o número) |

Labels inexistentes são criadas automaticamente ao aplicar na criação. Se o `gh` não existir ou a API recusar, **avise o usuário na resposta final** com o texto pronto da issue. Nunca pule o registro em silêncio.

## Classificação

Tipo (campo nativo `type` da issue):

| Tipo | Quando |
|---|---|
| `Feature` | funcionalidade nova ou evolução do que o pipeline faz |
| `Bug` | comportamento errado, falha de execução, dado incorreto |
| `Task` | manutenção, infra, dependências, documentação, refatoração, investigação |

Labels (só use as que existem; a combinação com `type` já diz o resto):
- Área, uma ou mais: `area:ingestion`, `area:sql`, `area:monitoring`, `area:costs`, `area:infra`, `area:warehouse`, `area:app`, `area:ai`.
- `data`: a mudança altera schema, views ou dados já gravados (exige cuidado de migração).

## Fluxo

1. **Antes de começar** qualquer trabalho novo, busque issue parecida na lista de abertas (estado aberto, palavras-chave do título). Se existir, use-a e comente nela; não duplique.
2. **Se não existir, crie** (ver a tabela acima): título curto no imperativo em português, `type`, labels e corpo com **Contexto**, **Critério de pronto** (checklist) e, se couber, **Impacto** (dados, schema, custo, cron).
3. **Problema encontrado no meio de outra tarefa**: abra issue separada. Se for parte de um trabalho maior, crie a issue e vincule-a como sub-issue do pai com o `id` devolvido na criação (não o número).
4. **Ao commitar**, cite a issue na mensagem: `Refs #n` no corpo. Quando o commit conclui a issue, use `Closes #n` apenas se o commit chega à branch padrão; em branch de sessão, feche manualmente (passo 5).
5. **Ao concluir**: comente o resultado (o que mudou, arquivos principais, impacto em dados ou schema, como validar) e feche com `state: closed` e `state_reason: completed`. Marque os itens do checklist no corpo. Trabalho abandonado fecha como `not_planned`; duplicada, como `duplicate` com `duplicate_of`.
6. **Na resposta final ao usuário**, diga em uma linha quais issues foram criadas, comentadas ou fechadas, com o número.
7. **Revisão ao fim da resposta.** Antes de enviar uma resposta que mudou o estado do trabalho (um commit, uma decisão do usuário, uma etapa concluída, uma informação nova que afeta uma issue), reveja as issues abertas relacionadas ao que mudou, nos dois repositórios quando couber: confira o corpo, os critérios de pronto e o estado contra a realidade. Marque critérios cumpridos (editando o corpo), comente quando a situação mudou, feche o que terminou e leve as decisões do usuário para a issue certa. Olhe só as issues afetadas, não o backlog inteiro. Respostas que são só conversa (explicação, opinião, pergunta) não precisam de revisão. Na dúvida sobre um critério cumprido (por exemplo, se depende de confirmação do usuário), deixe-o aberto e pergunte, sem marcar. Diga na mesma linha do passo 6 o que foi atualizado, por exemplo "Atualizei #21 (Project criado)"; se nada precisou mudar, não diga nada.
8. **Atualizar o quadro (obrigatório).** Sempre que houver qualquer mudança em issues (criar, editar, comentar, fechar, reabrir, vincular sub-issue), o quadro de issues deve ser atualizado antes de encerrar a resposta, com a skill `quadro-issues`. Uma vez por resposta, depois de todas as mudanças. Se não for possível, avise o usuário de que o quadro ficou desatualizado.

## Roteamento entre repositórios

Plano de 3 repositórios, com as issues no repositório do código a que se referem e um GitHub Project da conta como visão única (criado pelo usuário; o agente não o opera).

| Repositório | Cuida de | Situação |
|---|---|---|
| `clash-royale-ingestion` (este) | ingestão, infra, custos, monitoramento e as iniciativas que cruzam repositórios (ex.: #14) | existe |
| warehouse (dbt) | `area:warehouse` | ainda não criado |
| página de analytics | `area:app` | ainda não criado |

- Issue de uma só área vai para o repositório dessa área. Enquanto o repositório não existir, a issue fica aqui, com a label da área.
- Iniciativa que cruza repositórios fica na issue guarda-chuva daqui; as filhas ligam como sub-issues, inclusive em outro repositório (`parent_owner` e `parent_repo`).
- Ao criar um repositório novo, as issues abertas da área dele migram: transferir pela interface do GitHub ou recriar e fechar a antiga como `not_planned` com o link da nova.
- Em sessão na nuvem, registrar em outro repositório exige que ele esteja anexado à sessão (`add_repo`). Sem isso, registre aqui e avise o usuário.
- Cada repositório novo nasce com o mesmo kit: `CLAUDE.md`, esta skill, templates de issue e as mesmas labels e tipos.

## Regras

- Idioma: português, como no resto do projeto. Identificadores de código em inglês.
- Nunca coloque segredos nas issues: token da API, DSN do Neon, URL de ping do Healthchecks, senha de papéis do banco.
- Todo comentário ou corpo de issue escrito pelo agente termina com:
  `---` e `_Generated by [Claude Code](https://claude.ai/code)_`
- Não feche issue de outra pessoa nem reabra issue fechada sem pedido; abra uma nova referenciando a antiga.
- Mudança trivial (typo, formatação) não precisa de issue própria; cite-a no comentário da issue relacionada, se houver.
- Ao final de uma sessão com trabalho pendente, deixe a issue aberta com um comentário de estado (o que foi feito, o que falta) para a próxima sessão retomar sem depender de contexto de conversa.
