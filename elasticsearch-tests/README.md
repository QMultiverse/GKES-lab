# Elasticsearch Robot Framework Test Suite

## Overview
This test suite provides comprehensive testing for Elasticsearch operations using Robot Framework and Python. It includes functionality for:
- Connecting to Elasticsearch
- Ingesting data from CSV files and pandas DataFrames
- Retrieving and querying data
- Validating data integrity
- DataFrame operations using pandas

## Project Structure
```
robot-es-tests/
├── keywords/
│   └── es.robot                    # Reusable Elasticsearch keywords
├── libraries/
│   └── ElasticsearchLibrary.py     # Python library for ES operations
├── resources/
│   └── sample_employees.csv        # Sample test data
├── tests/
│   └── elasticsearch_tests.robot   # Main test scenarios
├── requirements.txt                # Python dependencies
└── README.md                       # This file
```

## Prerequisites
1. **Docker Desktop** running with ELK stack
2. **Python 3.8+** installed
3. **Elasticsearch running** on `localhost:9200`

## Setup Instructions

### Step 1: Ensure ELK Stack is Running
```bash
# Verify Elasticsearch is running
curl http://localhost:9200

# Should return cluster information
```

### Step 2: Install Python Dependencies
```bash
# Navigate to project directory
cd robot-es-tests

# Install required packages
pip install -r requirements.txt --break-system-packages
```

### Step 3: Verify Installation
```bash
# Check Robot Framework installation
robot --version

# Check Python packages
pip list | grep -E "robotframework|elasticsearch|pandas"
```

## Running the Tests

### Run All Tests
```bash
# From robot-es-tests directory
robot tests/elasticsearch_tests.robot
```

### Run Specific Test by Tag
```bash
# Run only smoke tests
robot --include smoke tests/elasticsearch_tests.robot

# Run ingestion tests
robot --include ingestion tests/elasticsearch_tests.robot

# Run query tests
robot --include query tests/elasticsearch_tests.robot

# Run end-to-end tests
robot --include e2e tests/elasticsearch_tests.robot
```

### Run Specific Test Case
```bash
# Run a specific test by name
robot --test "TC001: Verify Elasticsearch Connection" tests/elasticsearch_tests.robot

# Run multiple specific tests
robot --test "TC002*" --test "TC003*" tests/elasticsearch_tests.robot
```

### Generate Detailed Reports
```bash
# Run with custom output directory
robot --outputdir results tests/elasticsearch_tests.robot

# Run with custom log level
robot --loglevel DEBUG tests/elasticsearch_tests.robot
```

## Test Cases Overview

| Test Case | Description | Tags |
|-----------|-------------|------|
| TC001 | Verify Elasticsearch Connection | smoke, connection |
| TC002 | Ingest Sample Data Using DataFrame | ingestion, dataframe |
| TC003 | Ingest Data From CSV File | ingestion, csv |
| TC004 | Retrieve All Records And Validate Structure | retrieval, validation |
| TC005 | Query Records By Department | query, search |
| TC006 | Verify Data Integrity After Retrieval | validation, integrity |
| TC007 | Verify DataFrame Column Values | dataframe, columns |
| TC008 | Test Index Existence Check | utility, validation |
| TC009 | Comprehensive End-to-End Test | e2e, comprehensive |
| TC010 | Performance Test - Multiple Ingestions | performance, stress |

## Available Keywords (es.robot)

### Connection Keywords
- `Setup Elasticsearch Connection` - Establish ES connection
- `Teardown Elasticsearch Connection` - Disconnect from ES

### Data Ingestion Keywords
- `Create Test Index With Sample Data` - Create index with sample DataFrame
- `Ingest CSV Data Into Index` - Load and ingest CSV data

### Data Retrieval Keywords
- `Retrieve And Validate Data` - Retrieve all records and validate
- `Search Records By Department` - Query records by department

### Validation Keywords
- `Verify Index Contains Expected Records` - Check document count
- `Verify DataFrame Structure` - Validate DataFrame rows and columns

### Utility Keywords
- `Cleanup Test Index` - Delete test index
- `Get All Unique Values From Column` - Extract unique column values
- `Wait For Index To Be Ready` - Wait for index creation

## Python Library Methods

### Connection
- `connect_to_elasticsearch(host, port)` - Connect to ES cluster
- `disconnect_from_elasticsearch()` - Close ES connection

### Data Ingestion
- `ingest_data_from_csv(csv_file_path, index_name)` - Ingest CSV data
- `ingest_data_from_dataframe(dataframe, index_name)` - Ingest DataFrame

### Data Retrieval
- `retrieve_all_records(index_name)` - Get all records as DataFrame
- `retrieve_records_with_query(index_name, query_dict)` - Custom query

### Utilities
- `get_document_count(index_name)` - Get total document count
- `delete_index(index_name)` - Delete an index
- `index_exists(index_name)` - Check if index exists
- `create_sample_dataframe()` - Create sample test data

### DataFrame Operations
- `dataframe_should_contain_rows(df, count)` - Verify row count
- `dataframe_should_contain_column(df, column)` - Verify column exists
- `get_dataframe_column_values(df, column)` - Extract column values

## Configuration

### Modify Elasticsearch Connection
Edit `keywords/es.robot`:
```robot
*** Variables ***
${ES_HOST}       localhost
${ES_PORT}       9200
```

### Modify Test Index Name
Edit `tests/elasticsearch_tests.robot`:
```robot
*** Variables ***
${TEST_INDEX}    test-employee-index
```

## Viewing Test Results

After running tests, Robot Framework generates:
- `report.html` - High-level test report
- `log.html` - Detailed execution log
- `output.xml` - Machine-readable results

Open these files in a web browser:
```bash
# On Windows
start report.html

# On Mac/Linux
open report.html
```

## Troubleshooting

### Issue: "Connection refused" errors
**Solution:** Ensure Elasticsearch is running
```bash
docker ps
curl http://localhost:9200
```

### Issue: "ModuleNotFoundError: No module named 'elasticsearch'"
**Solution:** Install dependencies
```bash
pip install -r requirements.txt --break-system-packages
```

### Issue: Tests fail with "Index not found"
**Solution:** Tests automatically create/delete indexes. Check ES logs:
```bash
docker logs elasticsearch
```

### Issue: DataFrame assertions fail
**Solution:** Verify CSV file path is correct:
```bash
ls -la resources/sample_employees.csv
```

## Custom Test Data

### Create Your Own CSV
Create a CSV file in `resources/` with your data:
```csv
name,age,email,department,salary
Your Name,25,your.email@company.com,IT,50000
```

### Update Test to Use Custom CSV
```robot
*** Variables ***
${CSV_FILE}    ${CURDIR}/../resources/your_custom_data.csv
```

## Best Practices

1. **Always cleanup test indexes** - Use `Cleanup Test Index` in test setup
2. **Use tags effectively** - Tag tests for easy filtering
3. **Verify data after ingestion** - Always check document counts
4. **Use descriptive test names** - Follow TC### naming convention
5. **Log important information** - Use `Log` keyword for debugging

## Example: Adding a New Test

```robot
TC011: Your Custom Test
    [Documentation]    Description of what this test does
    [Tags]    custom    your-tag
    [Setup]    Cleanup Test Index    ${TEST_INDEX}
    
    # Your test steps here
    ${count}=    Create Test Index With Sample Data    ${TEST_INDEX}
    Should Be Equal As Numbers    ${count}    5
    
    Log    Test completed successfully
```

## Support

For issues or questions:
1. Check Elasticsearch is running: `curl http://localhost:9200`
2. Review test logs: `log.html`
3. Check Docker logs: `docker logs elasticsearch`
4. Verify Python dependencies: `pip list`

## License
Internal use only - Company confidential
