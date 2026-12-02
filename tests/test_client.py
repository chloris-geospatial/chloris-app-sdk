import json
import random
import pytest

import os
from unittest import mock

# workaround to import from src directory
import sys

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from chloris_app_sdk import ChlorisAppClient

test_resources_path = os.path.join(os.path.dirname(__file__), "test_resources")

TEST_ORGANIZATION_ID = 'dev-0183c887-4cb1-752d-8767-d328337a4312'
TEST_API = 'https://app-dev.chloris.earth/api/'



def test_client() -> None:
    # requires CHLORIS_REFRESH_TOKEN env variable to be set, makes real calls to AWS
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    id_token = client._get_id_token()
    assert id_token is not None
    creds = client._get_sts_temporary_credentials()
    assert creds is not None
    test_file = f"protected/{creds['IdentityId']}/{random.randint(0, 1000000)}_test.txt"
    client._upload_file(key=test_file, body="test")
    client._get_object_metadata(key=test_file)
    # test geojson boundary upload succeeds (remote url)
    boundary_path = client._upload_boundary_remote_geojson(
        "https://raw.githubusercontent.com/chloris-geospatial/chloris-app-sdk/main/tests/test_resources/test_small_site.geojson")
    assert boundary_path is not None

    # test boundary upload succeeds
    boundary_path = client._upload_boundary_file(os.path.join(test_resources_path, "test_small_site.geojson"))
    assert boundary_path is not None
    # test boundary upload fails (too large)
    with pytest.raises(Exception):
        client._upload_boundary_file(os.path.join(test_resources_path, "test_too_big_site.geojson"))

    # test site submission succeeds
    # the control must be a different area: the primary is cut out of it, so the same file would leave nothing
    reporting_unit = client.submit_site(
        label="site 1",
        boundary_path=os.path.join(test_resources_path, "test_small_site.geojson"),
        control_boundary_path=os.path.join(test_resources_path, "test_small_site2.geojson"),
        description="test description",
        tags=['test'],
        dryrun=True,
        notify=False,
        period_change_start_year=2000,
        period_change_end_year=2023
    )
    assert reporting_unit.get('reportingUnitId') is not None


def test_control_boundary_excludes_primary():
    # requires CHLORIS_REFRESH_TOKEN env variable to be set, makes real calls to AWS
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)
    site_file = os.path.join(test_resources_path, "test_small_site.geojson")

    primary_path = client._upload_boundary_file(site_file)
    # the control is fully covered by the primary, so cutting the primary out leaves nothing.
    # if the API ignored the exclude layer, this upload would succeed.
    with pytest.raises(ValueError, match="exclude area"):
        client._upload_boundary_file(site_file, exclude_geometry_path=primary_path)


def test_list_active_sites():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    reporting_units = client.list_active_sites()

    assert len(reporting_units) > 0


def test_search_sites():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    # derive a search substring from an existing site so the test is robust to fixture changes
    active_sites = client.list_active_sites()
    assert len(active_sites) > 0
    full_label = active_sites[0]["label"]
    # use the middle of the label to exercise substring (not just prefix) matching
    substring = full_label[1:-1] if len(full_label) > 2 else full_label

    results = client.search_sites(substring)

    assert len(results) > 0
    # every returned entry's label must contain the searched substring
    assert all(substring in r.get("label", "") for r in results)

    # results are globally sorted by analysisCompletedAt descending (non-completed last)
    sort_keys = [r.get("analysisCompletedAt") or "" for r in results]
    assert sort_keys == sorted(sort_keys, reverse=True)


def test_search_sites_empty_label_raises():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    # an empty or whitespace-only label is rejected; use list_active_sites() for "everything"
    with pytest.raises(ValueError):
        client.search_sites("")
    with pytest.raises(ValueError):
        client.search_sites("   ")


def test_get_reporting_unit():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    reporting_unit_id = '018a7b00-6d6f-79bd-8c2f-14624ead55c1'

    # using include_downloads=True will fetch the downloads index
    reporting_unit_entry = client.get_reporting_unit(reporting_unit_id, include_stats=True, include_layers_config=True, include_downloads=True)

    assert reporting_unit_entry['reportingUnitId'] == reporting_unit_id
    assert reporting_unit_entry['layersConfig'] is not None
    assert reporting_unit_entry['annualYears'] is not None
    # assert reporting_unit_entry['downloads'] is not None


def test__get_sts_temporary_credentials():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    creds = client._get_sts_temporary_credentials()

    assert creds is not None
    assert client._get_id_token() is not None

def test_delete_reporting_unit():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    # create a dryrun site to delete
    reporting_unit = client.submit_site(
        label="site to delete",
        boundary_path=os.path.join(test_resources_path, "test_small_site.geojson"),
        description="test delete",
        tags=['test'],
        dryrun=True,
        notify=False,
    )
    reporting_unit_id = reporting_unit['reportingUnitId']
    assert isinstance(reporting_unit_id, str) and len(reporting_unit_id) > 0

    # delete the site
    result = client.delete_reporting_unit(reporting_unit_id)
    assert 'deleted' in result['message'].lower()

    # verify the delete is persisted: a repeat delete is rejected as "already deleted".
    # Using get_reporting_unit here would only work for admin callers because deleted
    # entries are hidden from non-admins by the API's _redact_admin_data path.
    result2 = client.delete_reporting_unit(reporting_unit_id)
    assert 'already deleted' in result2['message'].lower()


def _offline_client(http_pool):
    # skip __init__ so no network calls or tokens are needed
    client = ChlorisAppClient.__new__(ChlorisAppClient)
    client._http_pool = http_pool
    client.api_endpoint = TEST_API
    client.organization_id = TEST_ORGANIZATION_ID
    client._get_id_token = lambda: "token"
    return client


def _response(status, body):
    return mock.Mock(status=status, data=json.dumps(body).encode("utf-8"))


@mock.patch("chloris_app_sdk.client.sleep")
def test_put_reporting_unit_retries_502(_sleep):
    pool = mock.Mock()
    pool.request.side_effect = [
        _response(502, {"message": "The site could not be submitted for analysis; please retry"}),
        _response(200, {"reportingUnitId": "abc"}),
    ]

    result = _offline_client(pool).put_reporting_unit({"label": "site"})

    assert result["reportingUnitId"] == "abc"
    assert pool.request.call_count == 2


@mock.patch("chloris_app_sdk.client.sleep")
def test_put_reporting_unit_gives_up_after_max_retries(_sleep):
    pool = mock.Mock()
    pool.request.return_value = _response(502, {"message": "The site could not be submitted for analysis; please retry"})

    with pytest.raises(Exception, match="502"):
        _offline_client(pool).put_reporting_unit({"label": "site"})
    # 1 initial attempt + 3 retries
    assert pool.request.call_count == 4


@mock.patch("chloris_app_sdk.client.sleep")
def test_put_reporting_unit_does_not_retry_gateway_502(_sleep):
    pool = mock.Mock()
    pool.request.return_value = _response(502, {"message": "Internal server error"})

    with pytest.raises(Exception, match="502"):
        _offline_client(pool).put_reporting_unit({"label": "site"})
    assert pool.request.call_count == 1


@mock.patch("chloris_app_sdk.client.sleep")
def test_put_reporting_unit_does_not_retry_502_with_allow_duplicate(_sleep):
    pool = mock.Mock()
    pool.request.return_value = _response(502, {"message": "The site could not be submitted for analysis; please retry"})

    with pytest.raises(Exception, match="502"):
        _offline_client(pool).put_reporting_unit({"label": "site", "allowDuplicate": True})
    assert pool.request.call_count == 1


@mock.patch("chloris_app_sdk.client.sleep")
def test_put_reporting_unit_does_not_retry_409(_sleep):
    pool = mock.Mock()
    pool.request.return_value = _response(409, {"message": "duplicate site"})

    with pytest.raises(Exception, match="409"):
        _offline_client(pool).put_reporting_unit({"label": "site"})
    assert pool.request.call_count == 1


def test_delete_collection():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    # create a collection to delete
    collection = client.put_collection({
        "organizationId": TEST_ORGANIZATION_ID,
        "label": "collection to delete",
        "description": "test delete",
        "reportingUnitIds": [],
    })
    reporting_unit_id = collection['reportingUnitId']
    assert isinstance(reporting_unit_id, str) and len(reporting_unit_id) > 0

    # delete the collection
    result = client.delete_collection(reporting_unit_id)
    assert 'deleted' in result['message'].lower()

    # verify the delete is persisted: a repeat delete is rejected as "already deleted".
    # Using get_reporting_unit here would only work for admin callers because deleted
    # entries are hidden from non-admins by the API's _redact_admin_data path.
    result2 = client.delete_collection(reporting_unit_id)
    assert 'already deleted' in result2['message'].lower()


@pytest.mark.skipif(os.environ.get('CHLORIS_ID_TOKEN') is not None and os.environ.get('CHLORIS_REFRESH_TOKEN') is None, reason="requires refresh token")
def test_refresh_tokens():
    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    assert client._get_id_token() is not None

    client.refresh_tokens()

    assert client._get_id_token() is not None
    assert client._get_sts_temporary_credentials() is not None

    client = ChlorisAppClient(TEST_ORGANIZATION_ID, api_endpoint=TEST_API)

    assert client._get_id_token() is not None
