"""Fixed value-free codes only; comparisons and exceptions retain their meaning."""
from .drive_run_state import StateError
from .aupay_card_reconciliation_diagnostics import exception_summary

GUARD_CODES = frozenset({
    'AR_CASE_001',
    'AR_CASE_002',
    'AR_CASE_003',
    'AR_AUTH_001',
    'AR_AUTH_002',
    'AR_AUTH_003',
    'AR_AUTH_004',
    'AP_APPROVAL_001',
    'AP_APPROVAL_002',
    'AP_BOUNDARY_001',
    'AP_BOUNDARY_002',
    'AP_BOUNDARY_003',
    'AP_BOUNDARY_004',
    'AP_BOUNDARY_005',
    'AP_BOUNDARY_006',
    'AP_BOUNDARY_007',
    'AP_BOUNDARY_008',
    'AP_BOUNDARY_009',
    'AP_BOUNDARY_010',
    'AP_BOUNDARY_011',
    'AP_BOUNDARY_012',
    'AP_BOUNDARY_013',
    'AP_BOUNDARY_014',
    'AP_PREVIEW_EVIDENCE_001',
    'AP_PREVIEW_EVIDENCE_002',
    'AP_PREVIEW_EVIDENCE_003',
    'AP_PREVIEW_EVIDENCE_004',
    'AP_PREVIEW_EVIDENCE_005',
    'AP_PREVIEW_EVIDENCE_006',
    'AP_PREVIEW_EVIDENCE_007',
    'AP_PREVIEW_EVIDENCE_008',
    'AP_PREVIEW_EVIDENCE_009',
    'AP_PRE_PAYLOAD_AMAZON_GMAIL',
    'AP_PRE_PAYLOAD_AU_PAY_CARD_GMAIL',
    'AP_PRE_PAYLOAD_BANK_PDF_DRIVE',
    'AP_PRE_PAYLOAD_PRODUCTION_RUN',
    'AP_PRE_PROOF_AMAZON_GMAIL_KEYS',
    'AP_PRE_PROOF_AMAZON_GMAIL_METADATA_DIGEST',
    'AP_PRE_PROOF_AMAZON_GMAIL_SHA256',
    'AP_PRE_PROOF_AU_PAY_CARD_GMAIL_KEYS',
    'AP_PRE_PROOF_AU_PAY_CARD_GMAIL_METADATA_DIGEST',
    'AP_PRE_PROOF_AU_PAY_CARD_GMAIL_SHA256',
    'AP_PRE_PROOF_BANK_PDF_DRIVE_KEYS',
    'AP_PRE_PROOF_BANK_PDF_DRIVE_METADATA_DIGEST',
    'AP_PRE_PROOF_BANK_PDF_DRIVE_SHA256',
    'AP_PRE_PROOF_PRODUCTION_RUN_KEYS',
    'AP_PRE_PROOF_PRODUCTION_RUN_METADATA_DIGEST',
    'AP_PRE_PROOF_PRODUCTION_RUN_SHA256',
    'AP_PRE_PROOF_SOURCES',
    'AP_PRE_PROTECTION_ACL',
    'AP_PRE_PROTECTION_DOCUMENTS',
    'AP_PRE_PROTECTION_FINANCIAL',
    'AP_PRE_PROTECTION_KEYS',
    'AP_PRE_PROTECTION_PEERS',
    'AP_PRE_PROTECTION_RULES',
    'AP_PROPOSED_001',
    'AP_PROPOSED_002',
    'AP_PROPOSED_003',
    'AP_PROPOSED_004',
    'AP_PROPOSED_005',
    'AP_PROPOSED_006',
    'AP_RECHECK_PAYLOAD_AMAZON_GMAIL',
    'AP_RECHECK_PAYLOAD_AU_PAY_CARD_GMAIL',
    'AP_RECHECK_PAYLOAD_BANK_PDF_DRIVE',
    'AP_RECHECK_PAYLOAD_PRODUCTION_RUN',
    'AP_RECHECK_PROOF_AMAZON_GMAIL_KEYS',
    'AP_RECHECK_PROOF_AMAZON_GMAIL_METADATA_DIGEST',
    'AP_RECHECK_PROOF_AMAZON_GMAIL_SHA256',
    'AP_RECHECK_PROOF_AU_PAY_CARD_GMAIL_KEYS',
    'AP_RECHECK_PROOF_AU_PAY_CARD_GMAIL_METADATA_DIGEST',
    'AP_RECHECK_PROOF_AU_PAY_CARD_GMAIL_SHA256',
    'AP_RECHECK_PROOF_BANK_PDF_DRIVE_KEYS',
    'AP_RECHECK_PROOF_BANK_PDF_DRIVE_METADATA_DIGEST',
    'AP_RECHECK_PROOF_BANK_PDF_DRIVE_SHA256',
    'AP_RECHECK_PROOF_PRODUCTION_RUN_KEYS',
    'AP_RECHECK_PROOF_PRODUCTION_RUN_METADATA_DIGEST',
    'AP_RECHECK_PROOF_PRODUCTION_RUN_SHA256',
    'AP_RECHECK_PROOF_SOURCES',
    'AP_RECHECK_PROTECTION_ACL',
    'AP_RECHECK_PROTECTION_DOCUMENTS',
    'AP_RECHECK_PROTECTION_FINANCIAL',
    'AP_RECHECK_PROTECTION_KEYS',
    'AP_RECHECK_PROTECTION_PEERS',
    'AP_RECHECK_PROTECTION_RULES',
    'AP_RECOVER_001',
    'AP_RECOVER_002',
    'AP_RUN_001',
    'AP_RUN_002',
    'AP_RUN_003',
    'AP_RUN_WRITER_001',
    'AP_VALIDATE_RECORD_001',
    'AP_VALIDATE_RECORD_002',
    'AP_VALIDATE_RECORD_003',
    'AP_VALIDATE_RECORD_004',
    'AP_VALIDATE_RECORD_005',
    'AP_VALIDATE_RECORD_006',
    'AR_APPROVAL_001',
    'AR_ARTIFACT_BYTES_001',
    'AR_ARTIFACT_BYTES_002',
    'AR_BOUNDARY_001',
    'AR_BOUNDARY_002',
    'AR_BOUNDARY_003',
    'AR_BOUNDARY_004',
    'AR_BOUNDARY_005',
    'AR_BOUNDARY_006',
    'AR_BOUNDARY_007',
    'AR_HISTORY_001',
    'AR_HISTORY_002',
    'AR_HISTORY_003',
    'AR_OBSERVATION_001',
    'AR_OBSERVATION_002',
    'AR_PREVIEW_EVIDENCE_001',
    'AR_PREVIEW_EVIDENCE_002',
    'AR_PREVIEW_EVIDENCE_003',
    'AR_PREVIEW_EVIDENCE_004',
    'AR_PREVIEW_EVIDENCE_005',
    'AR_PREVIEW_EVIDENCE_006',
    'AR_PREVIEW_EVIDENCE_007',
    'AR_PREVIEW_EVIDENCE_008',
    'AR_PRE_PAYLOAD_AMAZON_GMAIL',
    'AR_PRE_PAYLOAD_AU_PAY_CARD_GMAIL',
    'AR_PRE_PAYLOAD_BANK_PDF_DRIVE',
    'AR_PRE_PAYLOAD_PRODUCTION_RUN',
    'AR_PRE_PROOF_AMAZON_GMAIL_KEYS',
    'AR_PRE_PROOF_AMAZON_GMAIL_METADATA_DIGEST',
    'AR_PRE_PROOF_AMAZON_GMAIL_SHA256',
    'AR_PRE_PROOF_AU_PAY_CARD_GMAIL_KEYS',
    'AR_PRE_PROOF_AU_PAY_CARD_GMAIL_METADATA_DIGEST',
    'AR_PRE_PROOF_AU_PAY_CARD_GMAIL_SHA256',
    'AR_PRE_PROOF_BANK_PDF_DRIVE_KEYS',
    'AR_PRE_PROOF_BANK_PDF_DRIVE_METADATA_DIGEST',
    'AR_PRE_PROOF_BANK_PDF_DRIVE_SHA256',
    'AR_PRE_PROOF_PRODUCTION_RUN_KEYS',
    'AR_PRE_PROOF_PRODUCTION_RUN_METADATA_DIGEST',
    'AR_PRE_PROOF_PRODUCTION_RUN_SHA256',
    'AR_PRE_PROOF_SOURCES',
    'AR_PRE_PROTECTION_ACL',
    'AR_PRE_PROTECTION_DOCUMENTS',
    'AR_PRE_PROTECTION_FINANCIAL',
    'AR_PRE_PROTECTION_KEYS',
    'AR_PRE_PROTECTION_PEERS',
    'AR_PRE_PROTECTION_RULES',
    'AR_PROPOSED_001',
    'AR_PROPOSED_002',
    'AR_PROPOSED_003',
    'AR_PROPOSED_004',
    'AR_PROPOSED_005',
    'AR_PROPOSED_006',
    'AR_RECHECK_PAYLOAD_AMAZON_GMAIL',
    'AR_RECHECK_PAYLOAD_AU_PAY_CARD_GMAIL',
    'AR_RECHECK_PAYLOAD_BANK_PDF_DRIVE',
    'AR_RECHECK_PAYLOAD_PRODUCTION_RUN',
    'AR_RECHECK_PROOF_AMAZON_GMAIL_KEYS',
    'AR_RECHECK_PROOF_AMAZON_GMAIL_METADATA_DIGEST',
    'AR_RECHECK_PROOF_AMAZON_GMAIL_SHA256',
    'AR_RECHECK_PROOF_AU_PAY_CARD_GMAIL_KEYS',
    'AR_RECHECK_PROOF_AU_PAY_CARD_GMAIL_METADATA_DIGEST',
    'AR_RECHECK_PROOF_AU_PAY_CARD_GMAIL_SHA256',
    'AR_RECHECK_PROOF_BANK_PDF_DRIVE_KEYS',
    'AR_RECHECK_PROOF_BANK_PDF_DRIVE_METADATA_DIGEST',
    'AR_RECHECK_PROOF_BANK_PDF_DRIVE_SHA256',
    'AR_RECHECK_PROOF_PRODUCTION_RUN_KEYS',
    'AR_RECHECK_PROOF_PRODUCTION_RUN_METADATA_DIGEST',
    'AR_RECHECK_PROOF_PRODUCTION_RUN_SHA256',
    'AR_RECHECK_PROOF_SOURCES',
    'AR_RECHECK_PROTECTION_ACL',
    'AR_RECHECK_PROTECTION_DOCUMENTS',
    'AR_RECHECK_PROTECTION_FINANCIAL',
    'AR_RECHECK_PROTECTION_KEYS',
    'AR_RECHECK_PROTECTION_PEERS',
    'AR_RECHECK_PROTECTION_RULES',
    'AR_RECOVER_001',
    'AR_RECOVER_002',
    'AR_RECOVER_003',
    'AR_RECOVER_004',
    'AR_RUN_001',
    'AR_RUN_002',
    'AR_RUN_003',
    'AR_RUN_WRITER_001',
    'AR_SCHEDULED_EVIDENCE_001',
    'AR_SCHEDULED_EVIDENCE_002',
    'AR_SCHEDULED_EVIDENCE_003',
    'AR_SCHEDULED_EVIDENCE_004',
    'AR_SCHEDULED_EVIDENCE_005',
    'AR_SUCCESSFUL_JOB_001',
    'AR_SUCCESSFUL_JOB_002',
    'AR_SUCCESSFUL_JOB_003',
    'AR_SUCCESSFUL_JOB_004',
    'AR_UNSPECIFIED',
    'AR_VALIDATE_AUDITS_001',
    'AR_VALIDATE_AUDITS_002',
    'AR_VALIDATE_AUDITS_003',
    'AR_VALIDATE_AUDITS_004',
    'AR_VALIDATE_AUDITS_005',
    'AR_VALIDATE_AUDITS_006',
    'AR_VALIDATE_AUDITS_007',
    'AR_VALIDATE_AUDITS_008',
    'AR_VALIDATE_AUDITS_009',
    'AR_VALIDATE_AUDITS_010',
    'AR_VALIDATE_AUDITS_011',
    'AR_VALIDATE_RECORD_001',
    'AR_VALIDATE_RECORD_002',
    'AR_VALIDATE_RECORD_003',
    'AR_VALIDATE_RECORD_004',
    'AR_VALIDATE_RECORD_005',
    'AR_VALIDATE_RECORD_006',
    'AR_VALIDATE_SNAPSHOT_001',
    'AR_VALIDATE_SNAPSHOT_002',
    'AR_VALIDATE_SNAPSHOT_003',
    'AR_VALIDATE_SNAPSHOT_004',
    'AR_VALIDATE_SNAPSHOT_005',
})
SOURCES=('amazon_gmail','production_run','au_pay_card_gmail','bank_pdf_drive')
PROTECTION=('financial','documents','rules','acl','peers')
CONTEXTS=frozenset({'live_boundary','financial','money_book','rules','acl',
 *('document_'+s for s in ('money','money-reviews','money-migration','money-notices','journal')),
 *('observe_'+phase+'_'+s for phase in ('initial','repeat') for s in SOURCES),
 *(s+'_direct_readback' for s in SOURCES)})
CHILD_CODES={
 'state_target_mismatch':'AR_STATE_TARGET_MISMATCH',
 'state_changed_during_read':'AR_STATE_METADATA_CHANGED_DURING_READ',
 'financial_target_mismatch':'AR_FINANCIAL_TARGET_MISMATCH',
 'financial_sheet_missing':'AR_FINANCIAL_SHEET_MISSING',
 'financial_collection_incomplete':'AR_FINANCIAL_COLLECTION_INCOMPLETE',
 'financial_range_mismatch':'AR_FINANCIAL_RANGE_MISMATCH',
 'financial_snapshot_too_large':'AR_FINANCIAL_SNAPSHOT_TOO_LARGE',
}
LEDGER_CODES={
 'ledger_recovery_evidence_required':'AP_LEDGER_RECOVERY_EVIDENCE_REQUIRED',
 'ledger_recovery_pending_required':'AP_LEDGER_RECOVERY_PENDING_REQUIRED',
}
METADATA_FIELDS=frozenset({'id','parents','trashed','mimeType','version','modifiedTime','size','md5Checksum'})

def require(ok,code='AR_UNSPECIFIED'):
    if not ok:
        error=StateError('amazon_pending_recovery_guard_failed')
        error.recovery_guard_code=code if type(code) is str and code in GUARD_CODES else 'AR_UNSPECIFIED'
        raise error

def checked(context,operation):
    try:return operation()
    except Exception as error:
        if not getattr(error,'recovery_context',None) and type(context) is str and context in CONTEXTS:
            error.recovery_context=context
        raise

def failure_summary(error):
    result=exception_summary(error)
    code=getattr(error,'recovery_guard_code',None)
    # Never treat arbitrary exception text as a diagnostic code.
    if type(code) is not str or code not in GUARD_CODES:
        from .aupay_card_window_preview import Stop
        mapping=CHILD_CODES if isinstance(error,Stop) else LEDGER_CODES if isinstance(error,StateError) else {}
        code=mapping.get(error.args[0]) if error.args and type(error.args[0]) is str else None
    result['guard_code']=code if type(code) is str and (code in GUARD_CODES or code in CHILD_CODES.values() or code in LEDGER_CODES.values()) else 'AR_EXTERNAL_FAILURE'
    context=getattr(error,'recovery_context',None)
    if type(context) is str and context in CONTEXTS:result['guard_context']=context
    fields=getattr(error,'metadata_fields',())
    if type(fields) in (tuple,list,set,frozenset):
        selected=sorted(k for k in fields if type(k) is str and k in METADATA_FIELDS)
        if selected:result['metadata_mismatch_fields']=selected
    return result

def protection_match(actual,expected,prefix):
    for key in PROTECTION:
        require(actual.get(key)==expected.get(key),prefix+'_PROTECTION_'+key.upper())
    require(actual==expected,prefix+'_PROTECTION_KEYS')

def proofs_match(actual,expected,prefix,ignored=()):
    for source in SOURCES:
        if source in ignored:continue
        for field in ('sha256','metadata_digest'):
            require(actual[source].get(field)==expected[source].get(field),prefix+'_PROOF_'+source.upper()+'_'+field.upper())
        require(actual[source]==expected[source],prefix+'_PROOF_'+source.upper()+'_KEYS')
    require(set(actual)==set(expected),prefix+'_PROOF_SOURCES')

def payloads_match(actual,expected,prefix):
    for source,value in expected.items():
        require(actual[source]==value,prefix+'_PAYLOAD_'+source.upper())
