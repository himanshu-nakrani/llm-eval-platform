CREATE ROLE llm_eval_app LOGIN PASSWORD 'llm_eval_app' NOSUPERUSER NOCREATEROLE NOCREATEDB;
CREATE DATABASE llm_eval OWNER llm_eval_app;
CREATE DATABASE llm_eval_test OWNER llm_eval_app;

\connect llm_eval
CREATE EXTENSION IF NOT EXISTS vector;

\connect llm_eval_test
CREATE EXTENSION IF NOT EXISTS vector;
