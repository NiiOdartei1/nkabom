# Admin User Management

The administrator portal provides a searchable, paginated account directory at
`/admin/users` and an account detail view at
`/admin/users/<account_type>/<account_id>`. Both require an authenticated
administrator. Administrator accounts are visible only to SuperAdmins.

## Account scope and metrics

The registered-account summary counts public `User` accounts only. Administrator
accounts are provisioned separately through the existing CLI and are not public
registrations. SuperAdmins can select member or administrator account records
in the directory; ordinary administrators can access member records only.
Administrator role changes remain in the secure provisioning workflow and are
not available in this interface.

The summary reports total member accounts, active accounts, suspended accounts,
accounts with email verification still pending, and registrations during the
last 30 days. Active and verification states use the existing account and
`UserEmailVerificationState` data. Database errors are allowed to surface rather
than being presented as fabricated zero counts.

The directory supports name/email search, account status, email-verification
state, account type, registration-date range, and 20-record pages. Page links
preserve the selected filters. Account details show basic identity, status,
registration date, organization memberships, authentication events, and
account-administration history. Password hashes, verification/reset tokens,
professional profile content, and private documents are not included.

## Account actions and audit

Suspension and reactivation are POST actions protected by the application's
CSRF middleware. The administrator must provide an 8–500 character reason and
confirm the change in the browser. Actions are recorded in
`activity_audit_events` with the acting administrator, target account, reason,
and timestamp. Each change increments the target's `auth_version`, invalidating
existing sessions; reactivation does not restore prior sessions.

Administrators cannot change their own administrator account. Only a
SuperAdmin can suspend or reactivate another administrator account, and the
last active SuperAdmin cannot be suspended. Role promotion and demotion are not
supported here. Accounts that are inactive without an active suspension are
not eligible for reactivation in this workspace; this avoids overriding
existing verification or moderation decisions.

No schema change is required: the directory reuses the existing identity,
verification, organization-membership, authentication-audit, and activity-audit
tables.
