"""
Error codes for accounts app validation errors.

These codes are returned to the frontend for i18n translation.
Each code maps to a specific i18n key in the frontend locales.
"""

# Nickname validation errors
NICKNAME_REQUIRED = "validation.nickname.required"
NICKNAME_TOO_LONG = "validation.nickname.tooLong"
NICKNAME_ALREADY_TAKEN = "validation.nickname.alreadyTaken"
NICKNAME_INVALID = "validation.nickname.invalid"

# Username validation errors
USERNAME_REQUIRED = "validation.username.required"
USERNAME_TOO_SHORT = "validation.username.tooShort"  # min 5 characters
USERNAME_TOO_LONG = "validation.username.tooLong"  # max 30 characters
USERNAME_INVALID = "validation.username.invalid"
USERNAME_INVALID_PERIOD_FORMAT = "validation.username.invalidPeriodFormat"  # periods at start/end or consecutive
USERNAME_ALREADY_TAKEN = "validation.username.alreadyTaken"

# Email validation errors
EMAIL_REQUIRED = "validation.email.required"
EMAIL_INVALID = "validation.email.invalid"
EMAIL_ALREADY_REGISTERED = "validation.email.alreadyRegistered"

# Password validation errors
PASSWORD_REQUIRED = "validation.password.required"
PASSWORD_TOO_SHORT = "validation.password.tooShort"
PASSWORD_TOO_COMMON = "validation.password.tooCommon"
PASSWORD_ENTIRELY_NUMERIC = "validation.password.entirelyNumeric"
PASSWORD_TOO_SIMILAR = "validation.password.tooSimilar"
PASSWORD_MISMATCH = "validation.password.mismatch"
PASSWORD_SAME_AS_OLD = "validation.password.sameAsOld"

# Verification code errors
VERIFICATION_CODE_REQUIRED = "validation.verificationCode.required"
VERIFICATION_CODE_INVALID = "validation.verificationCode.invalid"
VERIFICATION_CODE_INVALID_OR_EXPIRED = "validation.verificationCode.invalidOrExpired"
VERIFICATION_CODE_TOO_MANY_ATTEMPTS = "validation.verificationCode.tooManyAttempts"

# Generic field errors
FIELD_REQUIRED = "validation.field.required"

# Authentication errors  
AUTHENTICATION_REQUIRED = "auth.errorAuthRequired"
AUTH_TOO_MANY_ATTEMPTS = "auth.errorTooManyAttempts"

# Password reset errors
PASSWORD_RESET_EMAIL_SENT = "auth.passwordReset.emailSent"
PASSWORD_RESET_INVALID_OR_EXPIRED = "auth.passwordReset.invalidOrExpired"
PASSWORD_RESET_LINK_EXPIRED = "auth.passwordReset.linkExpired"
PASSWORD_RESET_SUCCESS = "auth.passwordReset.success"


# Django's ValidationError codes do not depend on the request locale.
PASSWORD_ERRORS = {
    "password_too_short": PASSWORD_TOO_SHORT,
    "password_too_similar": PASSWORD_TOO_SIMILAR,
    "password_too_common": PASSWORD_TOO_COMMON,
    "password_entirely_numeric": PASSWORD_ENTIRELY_NUMERIC,
}


def password_error_keys(error):
    return [PASSWORD_ERRORS.get(item.code, "auth.errorGeneric") for item in error.error_list]
