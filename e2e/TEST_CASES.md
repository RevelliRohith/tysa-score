# TYSA Score — End-to-End (E2E) Test Cases

## 1. Authentication & Access Control (`auth.spec.ts`, `navigation.spec.ts`)
| ID | Title | Preconditions | Steps | Expected Result |
|----|-------|---------------|-------|-----------------|
| TC-AUTH-01 | Login Page Renders Correctly | Server running at `BASE_URL` | Navigate to `/accounts/login/` | Page title is `Sign In - TYSA Score`; email, password, Sign in button, and registration links are visible |
| TC-AUTH-02 | Password Visibility Toggle | On `/accounts/login/` | Fill password, click eye toggle button | Input `type` switches from `password` to `text` and back to `password` |
| TC-AUTH-03 | Invalid Login Shows Error | On `/accounts/login/` | Submit invalid email & password | Remains on `/accounts/login/` and displays error alert |
| TC-AUTH-04 | Navigate to Athlete Registration | On `/accounts/login/` | Click `Register as athlete` | Navigates to `/register/athlete/step-1/` |
| TC-AUTH-05 | Navigate to Judge Registration | On `/accounts/login/` | Click `Register as judge` | Navigates to `/judges/apply/` |
| TC-NAV-01 | Unauthenticated Root Redirect | Not logged in | Navigate to `/` | Redirects to `/accounts/login/` |
| TC-NAV-02 | Protected Routes Require Auth | Not logged in | Navigate to `/dashboard/`, `/championships/`, `/competition/stage/` | Redirects to `/accounts/login/` |

## 2. Public Registration Flows (`registration.spec.ts`)
| ID | Title | Preconditions | Steps | Expected Result |
|----|-------|---------------|-------|-----------------|
| TC-REG-01 | Athlete Registration Step 1 Loads | Server running | Navigate to `/register/athlete/step-1/` | Step 1 personal details form is visible |
| TC-REG-02 | Judge Registration Form Loads | Server running | Navigate to `/judges/apply/` | Universal judge application form is visible |

## 3. Authenticated & Competition Workflows (Extensible)
- **Championships**: Create, switch, and configure championship branding (`/championships/`).
- **Competition Operations**: District draw, chest number assignment, master roll, panel assignments, stage manager (`/competition/stage/`).
- **Scoring Desks**: Traditional D, Artistic Single/Pair D, Rhythmic Pair D (`/scoring/traditional-d/`).
- **Results & Certificates**: Generate and verify certificates (`/certificates/verify/`).
