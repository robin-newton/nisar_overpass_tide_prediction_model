# nisar_overpass_tide_prediction_model
python and R workflows for assessing nisar-driven drone campaign
## project structure
- 'data/': cached API responses
- 'R/': figure generation only
- 'src/': the whole analysis engine, one module per concern
- 'tests/': tests the logic that could be wrong silently while not mocking the network APIs whose schemas are the real risk
## environment
the project uses R and python
