-- ============================================================
-- ECOnnect: Limpeza de configs duplicados de client_billing
-- Execute com CUIDADO fazendo backup antes!
-- ============================================================

-- 1) Ver quantas duplicatas existem
SELECT client_code, billing_template_id, COUNT(*) as total,
       MIN(created_at) as mais_antigo, MAX(created_at) as mais_recente
FROM client_billing_configs
GROUP BY client_code, billing_template_id
HAVING COUNT(*) > 1
ORDER BY total DESC;

-- 2) Contar total antes da limpeza
SELECT COUNT(*) as total_antes FROM client_billing_configs;

-- 3) Deletar duplicatas, mantendo apenas o mais recente por (client_code, billing_template_id)
DELETE FROM client_billing_configs
WHERE id NOT IN (
    SELECT DISTINCT ON (client_code, billing_template_id) id
    FROM client_billing_configs
    ORDER BY client_code, billing_template_id, created_at DESC
);

-- 4) Contar total depois da limpeza
SELECT COUNT(*) as total_depois FROM client_billing_configs;

-- 5) Verificar groups huérfãos (sem clients)
SELECT bg.id, bg.name, bg.status, COUNT(bgc.id) as client_count
FROM billing_groups bg
LEFT JOIN billing_group_clients bgc ON bgc.group_id = bg.id
GROUP BY bg.id, bg.name, bg.status
HAVING COUNT(bgc.id) = 0;

-- 6) Resetar configs ativos para reavaliacao
-- (descomente se quiser forcar reprocessamento)
-- UPDATE client_billing_configs
-- SET next_check_date = NULL, last_pendencia_vencimento = NULL
-- WHERE is_active = true;
