# Static redaction rules for captured Cloud Run evidence (sed -E). capture_evidence.sh
# applies these after replacing the project id and number. Tested in test_a2a_cloud_run.
s/[Bb]earer [A-Za-z0-9._~+\/=-]+/Bearer [REDACTED]/g
s/\b([0-9]{1,3}\.){3}[0-9]{1,3}\b/<IP>/g
s/\b([0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}\b/<IP>/g
# E-mail addresses (for example the creator and lastModifier annotations in service.yaml).
# The runtime service account keeps its name: its domain starts with <PROJECT_ID> by now.
s/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/<EMAIL>/g
