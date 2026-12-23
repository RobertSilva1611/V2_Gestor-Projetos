# FluxoBI — Gestão de Projetos e Tarefas

Plataforma interna de gestão de projetos, tarefas e demandas de Business Intelligence, Automação e Office/Excel, desenvolvida em **Python** e **Streamlit**. O sistema conta com autenticação e controle de acesso por perfil (RBAC), criptografia de dados sensíveis, suporte híbrido a banco de dados (**SQLite** local / **PostgreSQL** em nuvem) e notificações automáticas por e-mail.

---

## Principais Funcionalidades

- **Gestão de Projetos com Codificação Automática:** Geração sequencial e padronizada por tipo de demanda:
  - **Power BI:** `BI-001`, `BI-002`, `BI-003`...
  - **Automação:** `AUT-001`, `AUT-002`, `AUT-003`...
  - **Office/Excel:** `EXC-001`, `EXC-002`, `EXC-003`...
- **Quadro Kanban e Tarefas:** Acompanhamento por etapas (`PROJETO`, `DESENVOLVIMENTO`, `FINALIZACAO`, `CONCLUIDA`), prioridades, categorias e responsáveis.
- **Dashboard e KPIs:** Visão geral de progresso, total de tarefas, entregas concluídas e prazos previstos.
- **Controle de Acesso (RBAC):** Perfis `ADMIN`, `GESTOR` e `DEV`, com sessão protegida por timeout configurável.
- **Notificações por E-mail (SMTP):** Envio assíncrono em HTML (Gmail ou qualquer servidor SMTP) ao atribuir projetos e tarefas, com link direto para a plataforma.
- **Segurança e Auditoria:**
  - Criptografia **Fernet** (`DATA_ENCRYPTION_KEY`) para descrições e detalhes sensíveis no banco.
  - Logs de auditoria para logins, criação/atualização de projetos, tarefas e status de envio de e-mails (`EMAIL_ENVIADO` / `EMAIL_FALHA`).
- **Banco Híbrido:** Funciona com **SQLite** em ambiente local e **PostgreSQL** (como Neon) em produção, alternando automaticamente via `DATABASE_URL`.

---

## Estrutura do Projeto

```text
Fluxo-Projetos/
├── app.py                    # Ponto de entrada da aplicação Streamlit
├── config.py                 # Leitura de variáveis (.env / Streamlit Secrets) e domínios
├── iniciar.bat               # Atalho para execução local no Windows
├── requirements.txt          # Dependências Python
├── auth/                     # Autenticação, sessão e permissões
│   ├── permissions.py
│   ├── session.py
│   └── users.py
├── components/               # Tema visual e componentes reutilizáveis (KPI cards)
│   └── theme.py
├── database/                 # Conexão SQLite/PostgreSQL, migrações, segurança e backup
│   ├── backup.py
│   ├── connection.py
│   ├── migrations.py
│   └── security.py
├── modules/                  # Páginas e regras de negócio
│   ├── admin_settings.py
│   ├── dashboard.py
│   ├── developers.py
│   ├── kanban_board.py
│   ├── projects.py
│   └── tasks.py
├── services/                 # Auditoria, cálculo de prazos e envio de e-mails
│   ├── audit.py
│   ├── notifications.py
│   └── time_calculation.py
└── storage/                  # Diretório de armazenamento (ignorado pelo Git)
