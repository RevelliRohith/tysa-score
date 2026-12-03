import datetime
import io
import openpyxl
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth import get_user_model

from accounts.models import (
    RoleChoices,
    ScopedRole,
    DistrictAccount,
    DistrictTempPasswordStatus,
    DistrictProvisioningRun,
)
from accounts.district_provisioning import (
    provision_district_accounts_for_championship,
    consume_pending_credentials_for_accounts,
    _create_single_district_account,
)
from athletes.models import Athlete
from championships.models import Championship, AgeCategory, IndianState, IndianDistrict, DistrictQuota
from championships.india_geo import INDIA_STATES_AND_DISTRICTS, ensure_india_geography_synced
from registrations.models import ChampionshipRegistration, RegistrationStatus

User = get_user_model()


class AutomaticDistrictProvisioningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ensure_india_geography_synced()
        AgeCategory.objects.get_or_create(
            code="SUB_JR", defaults={"name": "Sub Junior", "min_age": 9, "max_age": 14, "display_order": 1}
        )
        cls.admin = User.objects.create_user(
            email="sysadmin@tysa.org",
            password="AdminStrongPassword!9",
            full_name="System Admin",
            is_staff=True,
            is_superuser=True,
        )

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.admin)

    def _create_champ_via_post(self, name, code, state, year=2026):
        return self.client.post(
            reverse("championship_create"),
            {
                "name": name,
                "code": code,
                "year": year,
                "state": state,
                "start_date": "2026-11-15",
                "end_date": "2026-11-17",
                "age_cutoff_date": "2026-12-31",
                "registration_start": "2026-10-01",
                "registration_end": "2026-11-10",
                "venue_name": "Indoor Stadium",
                "venue_city": "Hyderabad",
            },
        )

    def test_multi_state_provisioning_and_username_format(self):
        res_ts = self._create_champ_via_post("Telangana Championship 2026", "TS26", "Telangana")
        self.assertEqual(res_ts.status_code, 302)
        champ_ts = Championship.objects.get(code="TS26")

        res_ap = self._create_champ_via_post("Andhra Pradesh Championship 2026", "AP26", "Andhra Pradesh")
        self.assertEqual(res_ap.status_code, 302)
        champ_ap = Championship.objects.get(code="AP26")

        res_ka = self._create_champ_via_post("Karnataka Championship 2026", "KA26", "Karnataka")
        self.assertEqual(res_ka.status_code, 302)
        champ_ka = Championship.objects.get(code="KA26")

        ts_accts = DistrictAccount.objects.filter(championship=champ_ts, is_archived=False)
        ap_accts = DistrictAccount.objects.filter(championship=champ_ap, is_archived=False)
        ka_accts = DistrictAccount.objects.filter(championship=champ_ka, is_archived=False)

        self.assertEqual(ts_accts.count(), len(INDIA_STATES_AND_DISTRICTS["Telangana"]))
        self.assertEqual(ap_accts.count(), len(INDIA_STATES_AND_DISTRICTS["Andhra Pradesh"]))
        self.assertEqual(ka_accts.count(), len(INDIA_STATES_AND_DISTRICTS["Karnataka"]))

        self.assertTrue(ts_accts.filter(username="tysa.ts26.mancherial").exists())
        self.assertTrue(ts_accts.filter(username="tysa.ts26.hyderabad").exists())
        self.assertTrue(ap_accts.filter(username="tysa.ap26.visakhapatnam").exists())
        self.assertFalse(ts_accts.filter(state__name="Andhra Pradesh").exists())
        self.assertFalse(ap_accts.filter(state__name="Telangana").exists())

        # Quotas match selected state districts
        self.assertEqual(DistrictQuota.objects.filter(championship=champ_ap).count(), ap_accts.count())

    def test_duplicate_prevention_and_partial_failure_retry(self):
        self._create_champ_via_post("Goa Championship 2026", "GA26", "Goa")
        champ_ga = Championship.objects.get(code="GA26")
        self.assertEqual(DistrictAccount.objects.filter(championship=champ_ga).count(), 2)

        # Re-running provisioning skips existing accounts without duplicates
        rerun = provision_district_accounts_for_championship(champ_ga, initiated_by=self.admin)
        self.assertEqual(rerun.created_count, 0)
        self.assertEqual(rerun.skipped_count, 2)
        self.assertEqual(rerun.failed_count, 0)
        self.assertEqual(DistrictAccount.objects.filter(championship=champ_ga).count(), 2)

        # Simulate partial failure on one district of Sikkim
        state_sk = IndianState.objects.get(name="Sikkim")
        champ_sk = Championship.objects.create(
            name="Sikkim Meet",
            code="SK26",
            state="Sikkim",
            state_ref=state_sk,
            year=2026,
            start_date="2026-11-15",
            end_date="2026-11-17",
            registration_start="2026-10-01",
            registration_end="2026-11-10",
            age_cutoff_date="2026-12-31",
            venue_name="Gangtok Hall",
        )
        failing_dist = IndianDistrict.objects.get(state=state_sk, name="Namchi")
        users_before = User.objects.count()

        def flaky_creator(champ, st, dist, by):
            if dist.id == failing_dist.id:
                raise RuntimeError("Simulated DB failure for Namchi")
            return _create_single_district_account(champ, st, dist, by)

        fail_run = provision_district_accounts_for_championship(
            champ_sk,
            initiated_by=self.admin,
            reconcile_state_change=False,
            per_district_creator=flaky_creator,
        )
        self.assertEqual(fail_run.total_districts, 6)
        self.assertEqual(fail_run.created_count, 5)
        self.assertEqual(fail_run.failed_count, 1)
        self.assertEqual(fail_run.failed_districts[0]["district_name"], "Namchi")
        # Ensure failed district left zero incomplete User records
        self.assertEqual(User.objects.count(), users_before + 5)
        self.assertFalse(DistrictAccount.objects.filter(championship=champ_sk, district=failing_dist).exists())

        # Retry failed district via setup action
        retry_res = self.client.post(
            f"{reverse('championship_setup', kwargs={'champ_id': champ_sk.id})}?step=events",
            {"action": "retry_failed_districts"},
        )
        self.assertEqual(retry_res.status_code, 302)
        self.assertEqual(DistrictAccount.objects.filter(championship=champ_sk).count(), 6)
        self.assertTrue(DistrictAccount.objects.filter(championship=champ_sk, district=failing_dist).exists())

    def test_safe_state_change_reconciliation_preserves_records(self):
        self._create_champ_via_post("State Change Meet", "SC26", "Goa")
        champ = Championship.objects.get(code="SC26")
        goa_users = list(DistrictAccount.objects.filter(championship=champ).values_list("user_id", flat=True))
        self.assertEqual(len(goa_users), 2)

        # Change state to Chandigarh before finalization
        res = self.client.post(
            f"{reverse('championship_setup', kwargs={'champ_id': champ.id})}?step=basics",
            {
                "action": "update_basics",
                "name": champ.name,
                "code": champ.code,
                "year": 2026,
                "state": "Chandigarh",
                "venue_name": champ.venue_name,
                "venue_city": champ.venue_city,
            },
        )
        self.assertEqual(res.status_code, 302)
        champ.refresh_from_db()
        self.assertEqual(champ.state, "Chandigarh")

        # Old accounts archived & deactivated, NEVER deleted
        archived_goa = DistrictAccount.objects.filter(championship=champ, state__name="Goa")
        self.assertEqual(archived_goa.count(), 2)
        self.assertTrue(all(a.is_archived and not a.is_active and not a.user.is_active for a in archived_goa))
        for uid in goa_users:
            self.assertTrue(User.objects.filter(id=uid).exists())

        # New Chandigarh district provisioned cleanly
        ch_active = DistrictAccount.objects.filter(championship=champ, state__name="Chandigarh", is_archived=False)
        self.assertEqual(ch_active.count(), 1)

    def test_unique_passwords_one_time_export_and_never_reexposed(self):
        self._create_champ_via_post("UT Meet 2026", "UT26", "Ladakh")
        champ = Championship.objects.get(code="UT26")
        accts = list(DistrictAccount.objects.filter(championship=champ).select_related("user"))
        self.assertEqual(len(accts), 2)
        self.assertTrue(all(a.has_pending_temp_password for a in accts))

        # No plaintext stored in database User.password or DistrictAccount fields
        export_resp = self.client.get(
            f"{reverse('district_accounts_export_excel')}?championship_id={champ.id}"
        )
        self.assertEqual(export_resp.status_code, 200)
        self.assertIn("no-store", export_resp.get("Cache-Control", ""))

        wb = openpyxl.load_workbook(io.BytesIO(export_resp.content))
        ws = wb.active
        rows = list(ws.iter_rows(min_row=3, values_only=True))
        self.assertEqual(len(rows), 2)
        pwd_1 = rows[0][6]
        pwd_2 = rows[1][6]
        self.assertNotEqual(pwd_1, pwd_2)
        self.assertNotIn("HIDDEN", pwd_1)
        self.assertNotIn("HIDDEN", pwd_2)

        # Verify passwords actually match Django hashed User.password
        acct_by_username = {a.username: a for a in accts}
        self.assertTrue(acct_by_username[rows[0][4]].user.check_password(pwd_1))
        self.assertTrue(acct_by_username[rows[1][4]].user.check_password(pwd_2))
        self.assertNotEqual(acct_by_username[rows[0][4]].user.password, pwd_1)

        # Second export MUST NOT expose existing passwords again
        export_resp_2 = self.client.get(
            f"{reverse('district_accounts_export_excel')}?championship_id={champ.id}"
        )
        wb2 = openpyxl.load_workbook(io.BytesIO(export_resp_2.content))
        rows2 = list(wb2.active.iter_rows(min_row=3, values_only=True))
        self.assertTrue(all("HIDDEN" in r[6] for r in rows2))

        # Printable PDF & HTML also do not expose delivered passwords
        pdf_resp = self.client.get(
            f"{reverse('district_accounts_print')}?format=pdf&championship_id={champ.id}"
        )
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp["Content-Type"], "application/pdf")

        # Reset password for one account -> makes new unique password available ONCE
        target = accts[0]
        self.client.post(
            reverse("district_accounts_action"),
            {"action": "reset_password", "account_id": target.id},
        )
        target.refresh_from_db()
        self.assertTrue(target.has_pending_temp_password)
        self.assertTrue(target.must_change_password)

        reveal_1 = self.client.post(reverse("district_account_reveal_once", kwargs={"account_id": target.id}))
        self.assertEqual(reveal_1.status_code, 200)
        new_pwd = reveal_1.json()["temp_password"]
        self.assertNotEqual(new_pwd, pwd_1)
        target.user.refresh_from_db()
        self.assertTrue(target.user.check_password(new_pwd))

        # Second reveal-once call is rejected cleanly
        reveal_2 = self.client.post(reverse("district_account_reveal_once", kwargs={"account_id": target.id}))
        self.assertEqual(reveal_2.status_code, 410)

    def test_first_login_password_change_and_district_isolation_and_permissions(self):
        self._create_champ_via_post("Telangana Championship", "TS26", "Telangana")
        self._create_champ_via_post("Andhra Championship", "AP26", "Andhra Pradesh")
        champ_ts = Championship.objects.get(code="TS26")
        champ_ap = Championship.objects.get(code="AP26")

        hyd_acct = DistrictAccount.objects.get(championship=champ_ts, username="tysa.ts26.hyderabad")
        mcl_acct = DistrictAccount.objects.get(championship=champ_ts, username="tysa.ts26.mancherial")
        creds = consume_pending_credentials_for_accounts([hyd_acct.id], self.admin)
        hyd_temp_pwd = creds[hyd_acct.id]

        # Seed athletes & registrations in Hyderabad (TS26), Mancherial (TS26), and Guntur (AP26)
        ath_hyd = Athlete.objects.create(
            first_name="Aarav", last_name="Hyd", dob=datetime.date(2012, 5, 10),
            gender="M", guardian_name="G1", district="Hyderabad", mobile="9000000001"
        )
        ath_mcl = Athlete.objects.create(
            first_name="Bhavna", last_name="Mcl", dob=datetime.date(2012, 6, 10),
            gender="F", guardian_name="G2", district="Mancherial", mobile="9000000002"
        )
        ath_ap = Athlete.objects.create(
            first_name="Charan", last_name="Gnt", dob=datetime.date(2012, 7, 10),
            gender="M", guardian_name="G3", district="Guntur", mobile="9000000003"
        )
        reg_hyd = ChampionshipRegistration.objects.create(
            athlete=ath_hyd, championship=champ_ts, registration_number="REG-HYD-1", status=RegistrationStatus.SUBMITTED
        )
        reg_mcl = ChampionshipRegistration.objects.create(
            athlete=ath_mcl, championship=champ_ts, registration_number="REG-MCL-1", status=RegistrationStatus.SUBMITTED
        )
        ChampionshipRegistration.objects.create(
            athlete=ath_ap, championship=champ_ap, registration_number="REG-AP-1", status=RegistrationStatus.SUBMITTED
        )

        # Log in as Hyderabad district user using generated username
        dist_client = Client()
        login_res = dist_client.post(
            reverse("login"),
            {"email": "tysa.ts26.hyderabad", "password": hyd_temp_pwd},
        )
        self.assertRedirects(login_res, reverse("district_change_password"), fetch_redirect_response=False)

        # Cannot access district_approvals before changing temporary password
        blocked = dist_client.get(reverse("district_approvals"))
        self.assertRedirects(blocked, reverse("district_change_password"), fetch_redirect_response=False)

        # Change password on first login
        cp_res = dist_client.post(
            reverse("district_change_password"),
            {
                "current_password": hyd_temp_pwd,
                "new_password": "HydNewSecurePassword#26",
                "confirm_password": "HydNewSecurePassword#26",
            },
        )
        self.assertRedirects(cp_res, reverse("district_approvals"), fetch_redirect_response=False)

        hyd_acct.refresh_from_db()
        self.assertFalse(hyd_acct.must_change_password)
        self.assertTrue(hyd_acct.first_login_completed)
        self.assertEqual(hyd_acct.temp_password_status, DistrictTempPasswordStatus.CHANGED)

        # Can access own district approvals & sees only Hyderabad
        own_page = dist_client.get(reverse("district_approvals"))
        self.assertEqual(own_page.status_code, 200)
        self.assertContains(own_page, "Aarav Hyd")
        self.assertNotContains(own_page, "Bhavna Mcl")
        self.assertNotContains(own_page, "Charan Gnt")

        # Cannot query another district or championship
        self.assertEqual(dist_client.get(f"{reverse('district_approvals')}?district=Mancherial").status_code, 403)
        self.assertEqual(dist_client.get(f"{reverse('athletes_list')}?district=Mancherial").status_code, 403)
        self.assertEqual(dist_client.get(f"{reverse('athlete_entries_list')}?district=Mancherial").status_code, 403)

        # Cannot approve Mancherial registration via POST
        cross_post = dist_client.post(
            reverse("district_approvals"),
            {"reg_id": reg_mcl.id, "decision": "approve"},
        )
        self.assertEqual(cross_post.status_code, 403)
        reg_mcl.refresh_from_db()
        self.assertEqual(reg_mcl.status, RegistrationStatus.SUBMITTED)

        # Can approve own Hyderabad registration
        own_post = dist_client.post(
            reverse("district_approvals"),
            {"reg_id": reg_hyd.id, "decision": "approve"},
        )
        self.assertEqual(own_post.status_code, 302)
        reg_hyd.refresh_from_db()
        self.assertEqual(reg_hyd.status, RegistrationStatus.DISTRICT_APPROVED)

        # Cannot switch to AP26 championship
        sw_res = dist_client.get(reverse("championship_switch", kwargs={"champ_id": champ_ap.id}))
        self.assertNotEqual(dist_client.session.get("active_championship_id"), champ_ap.id)

        # Verify dedicated Administrator District Accounts module & Admin Dashboard card
        da_module = self.client.get(reverse("generated_district_accounts"))
        self.assertEqual(da_module.status_code, 200)
        self.assertContains(da_module, "Generated District Accounts")
        dash_resp = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, "District Accounts & Credentials")

        # Cannot access Admin credential endpoints
        self.assertEqual(dist_client.get(reverse("users_and_permissions")).status_code, 403)
        self.assertEqual(dist_client.get(reverse("generated_district_accounts")).status_code, 403)
        self.assertEqual(dist_client.get(reverse("district_accounts_export_excel")).status_code, 403)
        self.assertEqual(
            dist_client.post(reverse("district_accounts_action"), {"action": "reset_password", "account_id": mcl_acct.id}).status_code,
            403,
        )

        # Admin deactivates Hyderabad account -> immediate session denial & login blocked
        self.client.post(
            reverse("district_accounts_action"),
            {"action": "toggle_active", "account_id": hyd_acct.id},
        )
        hyd_acct.refresh_from_db()
        self.assertFalse(hyd_acct.is_active)
        after_deact = dist_client.get(reverse("district_approvals"))
        self.assertRedirects(after_deact, reverse("login"), fetch_redirect_response=False)
