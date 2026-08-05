# AI-Powered Public Transport Demand Forecasting

[![Python 3.10](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Streamlit App](https://img.shields.io/badge/Streamlit-Dashboard-ff4b4b.svg)](https://streamlit.io/)

A national datathon-winning machine learning solution for predicting **MTA Subway** and **Bus** daily ridership in New York City (2020–2024 data). Features leakage-free feature engineering, time-series cross-validation, multi-model hyperparameter tuning, operational fleet allocation calculators, and an interactive Streamlit web dashboard.

---

## 📌 Executive Summary & Problem Context

Accurate public transport demand forecasting is crucial for municipal transit authorities to:
- Optimize fleet allocation and scheduling during peak vs off-peak hours.
- Reduce operational costs while maintaining high service frequency.
- Anticipate demand shocks caused by holidays, weekends, or weather anomalies.

This repository provides an end-to-end Machine Learning project structured specifically for national datathon submission, featuring 5 modular Jupyter Notebooks, an automated CLI pipeline (`main.py`), and a production Streamlit web application (`app.py`).

---

## 🏗️ System Architecture

```
Public-Transport-Demand-Forecasting/
├── data/
│   ├── raw/                  # Original MTA daily ridership CSV dataset (2020-2024)
│   └── processed/            # Cleaned MTA data & feature-engineered matrix
├── notebooks/                # Modular Step-by-Step Jupyter Notebooks
│   ├── 01_Data_Cleaning.ipynb
│   ├── 02_Feature_Engineering.ipynb
│   ├── 03_EDA.ipynb
│   ├── 04_Model_Building.ipynb
│   └── 05_Final_Model_Insights.ipynb
├── models/                   # Serialized ML artifacts (.joblib model files & scaler)
├── outputs/                  # High-resolution EDA figures & evaluation metrics report
├── app.py                    # Interactive Streamlit Web Dashboard
├── main.py                   # End-to-End CLI Pipeline (Clean, Feature, Train, Evaluate)
├── requirements.txt          # Pinned Python package dependencies
└── README.md                 # Project Documentation
```

---

## 🛡️ Data Leakage Prevention & Feature Engineering

### Critical Datathon Audit: Preventing Lookahead Bias
Standard random train/test splits lead to severe **data leakage** in time-series tasks by shuffling future observations into training folds. Furthermore, using pre-pandemic recovery percentages or target lag-0 directly inflates model $R^2$ scores artificially.

Our methodology enforces strict temporal integrity:
1. **Chronological Sorting**: Raw data is ordered strictly ascending by `Date`.
2. **Lag Features**: Lags ($t-1, t-7, t-14, t-30$) are computed relative to historical values.
3. **Rolling & EMA Statistics**: Rolling mean, standard deviation, and Exponential Moving Averages are computed strictly on `Lag1` ($t-1$).
4. **Time-Series Cross-Validation**: 5-fold `TimeSeriesSplit` cross-validation is used during hyperparameter tuning without temporal shuffling.

---

## 📊 Machine Learning Model Leaderboard (Empirical Results)

Evaluated on an 80/20 chronological holdout test set (Train: 2020-03-31 to 2023-09-13, Test: 2023-09-14 to 2024-07-25):

### Subway Ridership Forecasting
| Model | MAE | RMSE | MAPE (%) | WAPE (%) | $R^2$ Score | Directional Acc. (%) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Lag-7 Naive)** | 258,176 | 467,375 | 9.52% | 8.03% | 0.6628 | 84.13% |
| **Linear Regression** | 131,085 | 164,343 | 4.57% | 4.08% | 0.9583 | 91.11% |
| **Ridge Regression** | 138,742 | 176,707 | 4.85% | 4.32% | 0.9518 | 93.02% |
| **Decision Tree** | 161,377 | 212,139 | 5.56% | 5.02% | 0.9305 | 75.24% |
| **Random Forest** | 110,374 | 147,930 | 3.90% | 3.43% | 0.9662 | 92.70% |
| **XGBoost (Tuned)** | 110,989 | 142,746 | 3.99% | 3.45% | 0.9685 | 92.38% |
| **LightGBM** 🏆 | **106,458** | **138,495** | **3.82%** | **3.31%** | **0.9704** | **93.02%** |

### Bus Ridership Forecasting
| Model | MAE | RMSE | MAPE (%) | WAPE (%) | $R^2$ Score | Directional Acc. (%) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Lag-7 Naive)** | 94,271 | 168,083 | 10.01% | 8.62% | 0.6624 | 79.37% |
| **Linear Regression** 🏆 | **70,541** | **85,690** | **6.76%** | **6.45%** | **0.9123** | **83.17%** |
| **Ridge Regression** | 79,726 | 94,184 | 7.32% | 7.29% | 0.8940 | 90.79% |
| **XGBoost** | 93,211 | 108,138 | 10.00% | 8.53% | 0.8603 | 88.57% |

---

## 💡 Operational & Business Recommendations

1. **Fleet Allocation Calculator**:
   $$\text{Required Subway Trains (Peak)} = \left\lceil \frac{\text{Predicted Ridership} \times 0.12}{150 \times 8} \right\rceil$$
   $$\text{Required Buses (Peak)} = \left\lceil \frac{\text{Predicted Ridership} \times 0.12}{70} \right\rceil$$

2. **Demand Categorization Tiers**:
   - **High Demand (Top 25%)**: Deploy maximum active fleet frequency.
   - **Medium Demand (Mid 50%)**: Maintain standard weekday schedule.
   - **Low Demand (Bottom 25%)**: Optimize reduced schedule on weekends/holidays for cost reduction.

---

## 🚀 Quickstart & Execution Guide

### 1. Installation
```bash
git clone https://github.com/your-username/Public-Transport-Demand-Forecasting.git
cd Public-Transport-Demand-Forecasting/content/datathon'
pip install -r requirements.txt
```

### 2. Run End-to-End CLI Pipeline
```bash
# Execute cleaning, feature engineering, EDA generation, and model training
python main.py --run-all
```

### 3. Launch Streamlit Web Dashboard
```bash
streamlit run app.py
```

---

## 📜 License
This project is licensed under the MIT License.
