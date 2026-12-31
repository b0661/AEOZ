Residual load forecast models are now cached by scikit-learn version. After an upgrade that changes
scikit-learn, AEOZ retrains the monthly model instead of loading an incompatible saved estimator.
