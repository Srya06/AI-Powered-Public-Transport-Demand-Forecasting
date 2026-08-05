"""
AI-Powered Public Transport Demand Forecasting — Master Pipeline
Based exactly on: notebooks/01_Data_Cleaning_1.ipynb
"""

import os
import sys
import argparse
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')  # Non-interactive backend for saving plots
import matplotlib.pyplot as plt
import seaborn as sns
import joblib
import holidays

from sklearn.model_selection import train_test_split, RandomizedSearchCV
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.linear_model import LinearRegression
from sklearn.tree import DecisionTreeRegressor
from sklearn.ensemble import RandomForestRegressor
from xgboost import XGBRegressor
from lightgbm import LGBMRegressor

pd.set_option("display.max_columns", None)
pd.set_option("display.max_rows", 100)
plt.style.use("ggplot")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_MTA     = os.path.join(BASE_DIR, "data", "raw", "MTA_Daily_Ridership_Data__Beginning_2020.csv")
CLEAN_PATH  = os.path.join(BASE_DIR, "data", "processed", "clean_mta.csv")
FINAL_PATH  = os.path.join(BASE_DIR, "data", "processed", "final_dataset.csv")
MODELS_DIR  = os.path.join(BASE_DIR, "models")
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")
REPORTS_DIR = os.path.join(BASE_DIR, "outputs", "reports")
GRAPHS_DIR  = os.path.join(BASE_DIR, "outputs", "graphs")

for d in [MODELS_DIR, REPORTS_DIR, GRAPHS_DIR]:
    os.makedirs(d, exist_ok=True)


# ======================================================
# NOTEBOOK 1 — DATA CLEANING
# ======================================================
def clean_data():
    print("=" * 60)
    print("NOTEBOOK 1 — DATA CLEANING")
    print("=" * 60)

    # 1. Load Libraries (already imported)
    print("Libraries Imported Successfully!")

    # 2. Load Dataset
    mta = pd.read_csv(RAW_MTA)
    print("Dataset Loaded Successfully!")

    # 3. Dataset Overview
    print(f"Shape: {mta.shape}")
    print(f"Columns: {list(mta.columns)}")

    # 4. Statistical Summary (printed, not returned)
    print(mta.describe().T.to_string())

    # 5. Missing Values
    missing = pd.DataFrame({
        "Missing Values": mta.isnull().sum(),
        "Percentage": (mta.isnull().sum() / len(mta)) * 100
    })
    print(missing)

    # Handle Missing Values — Forward Fill then Backward Fill
    mta.ffill(inplace=True)
    mta.bfill(inplace=True)
    print("After imputation missing:", mta.isnull().sum().sum())

    # 6. Duplicates
    print("Duplicate Rows:", mta.duplicated().sum())
    mta.drop_duplicates(inplace=True)

    # 7. Rename Columns
    mta.rename(columns={
        'Subways: Total Estimated Ridership':                 'Subway_Ridership',
        'Subways: % of Comparable Pre-Pandemic Day':          'Subway_Percentage',
        'Buses: Total Estimated Ridership':                   'Bus_Ridership',
        'Buses: % of Comparable Pre-Pandemic Day':            'Bus_Percentage',
        'LIRR: Total Estimated Ridership':                    'LIRR_Ridership',
        'LIRR: % of Comparable Pre-Pandemic Day':             'LIRR_Percentage',
        'Metro-North: Total Estimated Ridership':             'MetroNorth_Ridership',
        'Metro-North: % of Comparable Pre-Pandemic Day':      'MetroNorth_Percentage',
        'Access-A-Ride: Total Scheduled Trips':               'AccessARide_Trips',
        'Access-A-Ride: % of Comparable Pre-Pandemic Day':    'AccessARide_Percentage',
        'Bridges and Tunnels: Total Traffic':                 'Bridge_Traffic',
        'Bridges and Tunnels: % of Comparable Pre-Pandemic Day': 'Bridge_Percentage',
        'Staten Island Railway: Total Estimated Ridership':   'StatenIsland_Ridership',
        'Staten Island Railway: % of Comparable Pre-Pandemic Day': 'StatenIsland_Percentage'
    }, inplace=True)

    # 8. Datetime Conversion
    mta["Date"] = pd.to_datetime(mta["Date"])

    # 9. Basic Date Features
    mta["Year"]      = mta["Date"].dt.year
    mta["Month"]     = mta["Date"].dt.month
    mta["Day"]       = mta["Date"].dt.day
    mta["DayOfWeek"] = mta["Date"].dt.dayofweek
    mta["WeekOfYear"]= mta["Date"].dt.isocalendar().week.astype(int)
    mta["Quarter"]   = mta["Date"].dt.quarter
    mta["Weekend"]   = (mta["DayOfWeek"] >= 5).astype(int)

    # 10. Holiday Feature
    us_holidays = holidays.US(years=range(2020, 2026))
    mta["Holiday"] = mta["Date"].dt.date.apply(lambda x: 1 if x in us_holidays else 0)

    # 11. Save
    mta.to_csv(CLEAN_PATH, index=False)

    print("=" * 60)
    print("NOTEBOOK 1 COMPLETED")
    print("=" * 60)
    print(f"Rows : {mta.shape[0]}")
    print(f"Columns : {mta.shape[1]}")
    print("Missing Values :", mta.isnull().sum().sum())
    print("Duplicate Rows :", mta.duplicated().sum())
    print(f"Dataset saved to {CLEAN_PATH}")

    return mta


# ======================================================
# NOTEBOOK 2 — FEATURE ENGINEERING
# ======================================================
def engineer_features():
    print("=" * 60)
    print("NOTEBOOK 2 — FEATURE ENGINEERING")
    print("=" * 60)

    # 2. Load Clean Dataset
    df = pd.read_csv(CLEAN_PATH)
    df["Date"] = pd.to_datetime(df["Date"])

    # 3. Sort Data chronologically
    df = df.sort_values("Date")
    df.reset_index(drop=True, inplace=True)

    # 4. Lag Features
    df["Subway_Lag_1"]  = df["Subway_Ridership"].shift(1)
    df["Subway_Lag_7"]  = df["Subway_Ridership"].shift(7)
    df["Subway_Lag_30"] = df["Subway_Ridership"].shift(30)
    df["Bus_Lag_1"]     = df["Bus_Ridership"].shift(1)
    df["Bus_Lag_7"]     = df["Bus_Ridership"].shift(7)
    df["Bus_Lag_30"]    = df["Bus_Ridership"].shift(30)

    # 5. Rolling Features
    df["Subway_Rolling7"]  = df["Subway_Ridership"].rolling(7).mean()
    df["Subway_Rolling30"] = df["Subway_Ridership"].rolling(30).mean()
    df["Bus_Rolling7"]     = df["Bus_Ridership"].rolling(7).mean()
    df["Bus_Rolling30"]    = df["Bus_Ridership"].rolling(30).mean()

    # Rolling Std
    df["Subway_STD7"] = df["Subway_Ridership"].rolling(7).std()
    df["Bus_STD7"]    = df["Bus_Ridership"].rolling(7).std()

    # 7. EMA
    df["Subway_EMA7"] = df["Subway_Ridership"].ewm(span=7).mean()
    df["Bus_EMA7"]    = df["Bus_Ridership"].ewm(span=7).mean()

    # 8. Growth Features (pct_change)
    df["Subway_Growth"] = df["Subway_Ridership"].pct_change()
    df["Bus_Growth"]    = df["Bus_Ridership"].pct_change()

    # 9. Cyclical Features
    df["Month_sin"] = np.sin(2 * np.pi * df["Month"] / 12)
    df["Month_cos"] = np.cos(2 * np.pi * df["Month"] / 12)
    df["Day_sin"]   = np.sin(2 * np.pi * df["DayOfWeek"] / 7)
    df["Day_cos"]   = np.cos(2 * np.pi * df["DayOfWeek"] / 7)

    # 10. Date Flags
    df["Month_Start"]   = df["Date"].dt.is_month_start.astype(int)
    df["Month_End"]     = df["Date"].dt.is_month_end.astype(int)
    df["Quarter_Start"] = df["Date"].dt.is_quarter_start.astype(int)
    df["Quarter_End"]   = df["Date"].dt.is_quarter_end.astype(int)

    # 11. Remove NaN
    df.dropna(inplace=True)
    df.reset_index(drop=True, inplace=True)

    # 13. Save Dataset
    df.to_csv(FINAL_PATH, index=False)

    print("=" * 50)
    print("FEATURE ENGINEERING COMPLETE")
    print("=" * 50)
    print("Shape :", df.shape)
    print("Missing :", df.isnull().sum().sum())
    print("Columns :", len(df.columns))
    print(f"Saved to {FINAL_PATH}")

    return df


# ======================================================
# NOTEBOOK 3 — EDA
# ======================================================
def generate_eda():
    print("=" * 60)
    print("NOTEBOOK 3 — EDA")
    print("=" * 60)

    df = pd.read_csv(FINAL_PATH)
    df["Date"] = pd.to_datetime(df["Date"])

    # Plot 1: Daily Subway Ridership
    fig, ax = plt.subplots(figsize=(16, 6))
    ax.plot(df["Date"], df["Subway_Ridership"])
    ax.set_title("Daily Subway Ridership")
    ax.set_xlabel("Date")
    ax.set_ylabel("Passengers")
    fig.savefig(os.path.join(GRAPHS_DIR, "subway_trend.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 2: Daily Bus Ridership
    fig, ax = plt.subplots(figsize=(16, 6))
    ax.plot(df["Date"], df["Bus_Ridership"], color="orange")
    ax.set_title("Daily Bus Ridership")
    fig.savefig(os.path.join(GRAPHS_DIR, "bus_trend.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 3: Bus vs Subway
    fig, ax = plt.subplots(figsize=(16, 6))
    ax.plot(df["Date"], df["Subway_Ridership"], label="Subway")
    ax.plot(df["Date"], df["Bus_Ridership"], label="Bus")
    ax.legend()
    ax.set_title("Bus vs Subway Ridership")
    fig.savefig(os.path.join(GRAPHS_DIR, "subway_vs_bus.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 4: Average Monthly Ridership
    monthly = df.groupby("Month")[["Subway_Ridership", "Bus_Ridership"]].mean()
    monthly.plot(figsize=(12, 6))
    plt.title("Average Monthly Ridership")
    plt.savefig(os.path.join(GRAPHS_DIR, "monthly_avg.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 5: Average Weekday Ridership
    weekday = df.groupby("DayOfWeek")[["Subway_Ridership"]].mean()
    weekday.plot(kind="bar", figsize=(10, 5))
    plt.title("Average Weekday Ridership")
    plt.savefig(os.path.join(GRAPHS_DIR, "weekday_avg.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 6: Holiday Effect
    fig, ax = plt.subplots()
    sns.boxplot(x="Holiday", y="Subway_Ridership", data=df, ax=ax)
    ax.set_title("Holiday Effect on Subway Ridership")
    fig.savefig(os.path.join(GRAPHS_DIR, "holiday_effect.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 7: Weekend Effect
    fig, ax = plt.subplots()
    sns.boxplot(x="Weekend", y="Subway_Ridership", data=df, ax=ax)
    ax.set_title("Weekend Effect on Subway Ridership")
    fig.savefig(os.path.join(GRAPHS_DIR, "weekend_effect.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Plot 8: Correlation Heatmap
    fig, ax = plt.subplots(figsize=(18, 12))
    sns.heatmap(df.corr(numeric_only=True), cmap="coolwarm", annot=False, ax=ax)
    ax.set_title("Feature Correlation Heatmap")
    fig.savefig(os.path.join(GRAPHS_DIR, "correlation_heatmap.png"), dpi=150, bbox_inches="tight")
    plt.close()

    print("=" * 60)
    print("EDA COMPLETED")
    print("=" * 60)
    print("Total Features :", len(df.columns))
    print("Total Rows :", len(df))
    print("Average Subway Ridership :", df["Subway_Ridership"].mean())
    print("Average Bus Ridership :", df["Bus_Ridership"].mean())
    print(f"EDA plots saved to {GRAPHS_DIR}")


# ======================================================
# NOTEBOOK 4 — MODEL BUILDING
# ======================================================
def train_models():
    print("=" * 60)
    print("NOTEBOOK 4 — MODEL BUILDING")
    print("=" * 60)

    # 2. Load Dataset
    df = pd.read_csv(FINAL_PATH)

    # 3-4. Feature Selection
    drop_cols = ["Date", "Subway_Ridership"]
    X = df.drop(columns=drop_cols)
    y = df["Subway_Ridership"]

    # 5. Train/Test Split (shuffle=False for time-series integrity)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, shuffle=False
    )

    print(f"Train size: {len(X_train)}, Test size: {len(X_test)}")

    # 6. Models
    models = {
        "Linear Regression": LinearRegression(),
        "Decision Tree":     DecisionTreeRegressor(random_state=42),
        "Random Forest":     RandomForestRegressor(random_state=42),
        "XGBoost":           XGBRegressor(random_state=42),
        "LightGBM":          LGBMRegressor(random_state=42, verbose=-1)
    }

    # 7. Train & Evaluate
    results_list = []
    for name, model in models.items():
        model.fit(X_train, y_train)
        pred = model.predict(X_test)

        mae  = mean_absolute_error(y_test, pred)
        rmse = np.sqrt(mean_squared_error(y_test, pred))
        r2   = r2_score(y_test, pred)

        results_list.append([name, mae, rmse, r2])
        print(name)
        print("MAE :", mae)
        print("RMSE:", rmse)
        print("R2  :", r2)
        print("-" * 40)

    # 8. Results DataFrame
    results = pd.DataFrame(results_list, columns=["Model", "MAE", "RMSE", "R2"])
    results.sort_values(by="R2", ascending=False, inplace=True)
    print(results.to_string(index=False))

    # 9. Best Model
    best_model_name = results.iloc[0]["Model"]
    print(f"\nBest Model: {best_model_name}")
    best_model = models[best_model_name]

    joblib.dump(best_model, os.path.join(MODELS_DIR, "best_model.pkl"))
    print("Best Model Saved")

    # 10. Actual vs Predicted Plot
    pred = best_model.predict(X_test)
    fig, ax = plt.subplots(figsize=(15, 6))
    ax.plot(y_test.values, label="Actual")
    ax.plot(pred, label="Predicted")
    ax.legend()
    ax.set_title("Actual vs Predicted Subway Ridership")
    fig.savefig(os.path.join(GRAPHS_DIR, "actual_vs_predicted.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # 11. Feature Importance (if available)
    if hasattr(best_model, "feature_importances_"):
        importance = pd.DataFrame({
            "Feature": X.columns,
            "Importance": best_model.feature_importances_
        }).sort_values(by="Importance", ascending=False)

        fig, ax = plt.subplots(figsize=(10, 8))
        ax.barh(importance["Feature"], importance["Importance"])
        ax.invert_yaxis()
        ax.set_title("Feature Importance")
        fig.savefig(os.path.join(GRAPHS_DIR, "feature_importance.png"), dpi=150, bbox_inches="tight")
        plt.close()

        importance.to_csv(os.path.join(REPORTS_DIR, "feature_importance.csv"), index=False)

    # Save Metrics
    results.to_csv(os.path.join(REPORTS_DIR, "model_metrics.csv"), index=False)
    print("Metrics saved successfully!")

    print("=" * 60)
    print("MODEL BUILDING COMPLETED")
    print("=" * 60)

    return models, best_model_name, X_train, X_test, y_train, y_test


# ======================================================
# NOTEBOOK 5 — HYPERPARAMETER TUNING & BUSINESS INSIGHTS
# ======================================================
def tune_and_insights():
    print("=" * 60)
    print("NOTEBOOK 5 — HYPERPARAMETER TUNING & BUSINESS INSIGHTS")
    print("=" * 60)

    # 2. Load Data — use Target = next-day Subway_Ridership
    df = pd.read_csv(FINAL_PATH)
    df["Target"] = df["Subway_Ridership"].shift(-1)
    df.dropna(inplace=True)

    X = df.drop(columns=["Date", "Subway_Ridership", "Target"])
    y = df["Target"]

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, shuffle=False)

    # Hyperparameter Tuning — Random Forest
    param_grid = {
        "n_estimators":     [100, 200, 300],
        "max_depth":        [10, 20, 30, None],
        "min_samples_split":[2, 5, 10],
        "min_samples_leaf": [1, 2, 4]
    }

    rf = RandomForestRegressor(random_state=42)
    random_search = RandomizedSearchCV(
        rf, param_distributions=param_grid,
        n_iter=10, cv=3, scoring="r2",
        n_jobs=-1, random_state=42
    )
    print("Running hyperparameter search (RandomizedSearchCV)...")
    random_search.fit(X_train, y_train)

    print("Best Parameters:", random_search.best_params_)

    # Evaluate Tuned Model
    best_rf = random_search.best_estimator_
    pred = best_rf.predict(X_test)

    mae  = mean_absolute_error(y_test, pred)
    rmse = np.sqrt(mean_squared_error(y_test, pred))
    r2   = r2_score(y_test, pred)

    print("MAE :", mae)
    print("RMSE:", rmse)
    print("R2  :", r2)

    # Save Final Model
    joblib.dump(best_rf, os.path.join(MODELS_DIR, "final_model.pkl"))
    print("Final Model Saved")

    # Feature Importance
    importance = pd.DataFrame({
        "Feature": X.columns,
        "Importance": best_rf.feature_importances_
    }).sort_values(by="Importance", ascending=False)

    importance.to_csv(os.path.join(REPORTS_DIR, "feature_importance.csv"), index=False)

    fig, ax = plt.subplots(figsize=(12, 8))
    ax.barh(importance["Feature"], importance["Importance"])
    ax.invert_yaxis()
    ax.set_title("Feature Importance (Tuned Model)")
    fig.savefig(os.path.join(GRAPHS_DIR, "feature_importance_tuned.png"), dpi=150, bbox_inches="tight")
    plt.close()

    # Demand Categories
    df["Demand_Level"] = pd.qcut(df["Target"], q=3, labels=["Low", "Medium", "High"])

    def recommendation(level):
        if level == "Low":
            return "Normal Bus and Subway Frequency"
        elif level == "Medium":
            return "Increase Bus Frequency by 10%"
        else:
            return "Increase Bus Frequency by 20% and Deploy Additional Metro Services"

    df["Recommendation"] = df["Demand_Level"].apply(recommendation)

    fig, ax = plt.subplots()
    sns.countplot(x="Demand_Level", data=df, ax=ax)
    ax.set_title("Demand Categories")
    fig.savefig(os.path.join(GRAPHS_DIR, "demand_categories.png"), dpi=150, bbox_inches="tight")
    plt.close()

    print("=" * 60)
    print("FINAL MODEL")
    print("=" * 60)
    print("Best Parameters:", random_search.best_params_)
    print()
    print("MAE :", mae)
    print("RMSE:", rmse)
    print("R2  :", r2)
    print()
    print("Project Completed Successfully")


# ======================================================
# MAIN CLI
# ======================================================
def main():
    parser = argparse.ArgumentParser(description="Public Transport Demand Forecasting Pipeline")
    parser.add_argument('--clean',    action='store_true', help="Run Notebook 1: Data Cleaning")
    parser.add_argument('--features', action='store_true', help="Run Notebook 2: Feature Engineering")
    parser.add_argument('--eda',      action='store_true', help="Run Notebook 3: EDA")
    parser.add_argument('--train',    action='store_true', help="Run Notebook 4: Model Building")
    parser.add_argument('--tune',     action='store_true', help="Run Notebook 5: Hyperparameter Tuning & Insights")
    parser.add_argument('--run-all',  action='store_true', help="Run Full Pipeline (Notebooks 1-5)")

    args = parser.parse_args()

    if args.run_all or len(sys.argv) == 1:
        clean_data()
        engineer_features()
        generate_eda()
        train_models()
        tune_and_insights()
        print("\nFull Pipeline Executed Successfully!")
    else:
        if args.clean:    clean_data()
        if args.features: engineer_features()
        if args.eda:      generate_eda()
        if args.train:    train_models()
        if args.tune:     tune_and_insights()

if __name__ == '__main__':
    main()
