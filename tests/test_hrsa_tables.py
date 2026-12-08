"""Synthetic HRSA workbook. The unit suite does not download the public file."""

from openpyxl import Workbook

from care_ops_agent.public.hrsa_tables import parse_hrsa_attributes


def _book(path):
    book = Workbook()
    sheets = {
        "HealthCenterInfo": [["BHCMISID", "GrantNumber"], ["10030", "H80CS00001"]],
        "Table3A": [[
            "BHCMISID",
            "T3a_L1_Ca", "T3a_L1_Cb",
            "T3a_L19_Ca", "T3a_L19_Cb",
            "T3a_L34_Ca", "T3a_L34_Cb",
            "T3a_L39_Ca", "T3a_L39_Cb",
        ], ["10030", 10, 10, 30, 30, 20, 0, 60, 60]],
        "Table3B": [[
            "BHCMISID", "T3b_L3_Cd", "T3b_L5_Cd", "T3b_L8_Ca", "T3b_L8_Cd", "T3b_L12_Ca",
        ], ["10030", 40, 60, 25, 100, 10]],
        "Table4": [[
            "BHCMISID", "T4_L1_Ca", "T4_L6_Ca",
            "T4_L7_Ca", "T4_L7_Cb", "T4_L8_Ca", "T4_L8_Cb",
            "T4_L9_Ca", "T4_L9_Cb", "T4_L11_Ca", "T4_L11_Cb",
            "T4_L12_Ca", "T4_L12_Cb",
        ], ["10030", 40, 100, 10, 0, 50, 0, 20, 0, 20, 0, 100, 0]],
        "Table5": [["BHCMISID", "T5_L34_Ca", "T5_L34_Cb", "T5_L34_Cb2"], ["10030", 12, 400, 100]],
        "Table8A": [["BHCMISID", "T8a_L17_Cc"], ["10030", 12000]],
        "Table9D": [["BHCMISID", "T9d_L14_Cb"], ["10030", 8000]],
        "Table9E": [["BHCMISID", "T9e_L11_Ca"], ["10030", 15000]],
        "HITInformation": [["BHCMISID", "Tehr_L1_Ca", "Tehr_L1a2_Ca"], ["10030", "Yes", "Epic"]],
        "Workforce": [["BHCMISID", "Twfc_L1_Ca"], ["10030", "Yes"]],
        "HealthCenterSiteInfo": [[
            "BHCMISID", "ServiceAreaPopulation", "LocationType", "LocationSetting", "TotalWeeklyHoursOfOperation",
        ], ["10030", "Rural", "Permanent", "All Other Clinic Types", 40],
           ["10030", "Urban", "Permanent", "All Other Clinic Types", 40]],
        "HealthCenterZipCodes": [[
            "BHCMISID", "None_UninsuredPatients", "Medicaid_CHIP_OtherPublicPatients",
            "MedicarePatients", "PrivatePatients",
        ], ["10030", 4, 20, 6, 8], ["10030", 6, 30, 4, 2]],
        "Table7Clinicalmeasures": [[
            "BHCMISID", "Race", "%ofPatientswithHbA1c>9%", "%ofPatientswithControlledBloodPressure",
        ], ["10030", "Black", 20, 40], ["10030", "White", 10, 80], ["10030", "Total", 15, 60]],
        "Edits": [["BHCMISID", "EditStatus"], ["10030", "Open"], ["10030", "Satisfied"]],
    }
    first = True
    for name, rows in sheets.items():
        sheet = book.active if first else book.create_sheet(name)
        sheet.title = name
        first = False
        for row in rows:
            sheet.append(row)
    book.save(path)


def test_attributes_are_shares_for_one_center(tmp_path):
    path = tmp_path / "H80.xlsx"
    _book(path)
    row = parse_hrsa_attributes(path)["010030"]
    assert row["grant_number"] == "H80CS00001"
    assert row["patients"] == 120
    assert row["pct_under_18"] == 16.7
    assert row["pct_18_to_64"] == 50.0
    assert row["pct_65_plus"] == 16.7
    assert row["pct_hispanic"] == 25.0
    assert row["pct_black"] == 40.0
    assert row["pct_below_100_fpl"] == 40.0
    assert row["pct_uninsured"] == 10.0
    assert row["pct_medicaid"] == 50.0
    assert row["pct_medicare"] == 20.0
    assert row["pct_private"] == 20.0
    assert row["ftes_per_1000"] == 100.0
    assert row["cost_per_patient"] == 100.0
    assert row["pct_rural"] == 50.0
    assert row["location_type"] == "Permanent"
    assert row["open_edits"] == 1
    assert row["ehr_in_use"] == "Yes"
    assert row["diabetes_worst_race"] == "Black"
    assert row["diabetes_worst_pct"] == 20.0
    assert row["bp_worst_race"] == "Black"
    assert row["zip_count"] == 2
    assert row["zip_uninsured"] == 10
