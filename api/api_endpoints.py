from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import joblib
import os
from typing import Optional

app = FastAPI(title="Car Price Prediction API")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
MODEL_PATH = os.path.join(os.path.dirname(__file__), "model.joblib")

# Load the pre-trained model once at startup
model = None
if os.path.exists(MODEL_PATH):
    model = joblib.load(MODEL_PATH)
    print(f"Model loaded successfully from {MODEL_PATH}")
else:
    print(f"WARNING: Model file not found at {MODEL_PATH}")
    print("The /predict endpoint will return an error until the model file is placed.")


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------
class CarFeatures(BaseModel):
    """Input features for car price prediction."""
    title: str = Field(..., description="Listing title")
    price: float = Field(..., description="Car price in PKR", gt=0)
    city: str = Field(..., description="City name")
    model: int = Field(..., description="Make year", ge=1900, le=2100)
    mileage: float = Field(..., description="Mileage in kilometres", ge=0)
    fuel_type: str = Field(..., description="Fuel type (e.g. Petrol, Diesel, Hybrid)")
    transmission: str = Field(..., description="Transmission type (e.g. Automatic, Manual)")
    registered: str = Field(..., description="Registered city")
    color: str = Field(..., description="Vehicle color")
    assembly: str = Field(..., description="Assembly (e.g. Imported, Local)")
    engine_capacity: float = Field(..., description="Engine capacity in cc", gt=0)
    post_date: str = Field(..., description="Listing posted date (YYYY-MM-DD)")
    price_category: str = Field(..., description="Price category")
    mileage_category: str = Field(..., description="Mileage category")
    post_day_of_week: str = Field(..., description="Day of week listing was posted")
    vehicle_age: float = Field(..., description="Vehicle age in years", ge=0)


class PredictionResponse(BaseModel):
    """Response model for car price prediction."""
    predicted_price: float = Field(..., description="Predicted car price in PKR")
    input_features: CarFeatures


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/")
async def root():
    return {"message": "Car Price Prediction API"}


@app.post("/predict", response_model=PredictionResponse)
async def predict(car: CarFeatures):
    """
    Predict car price using the pre-trained model.
    
    Accepts car features and returns the predicted price.
    The model file (model.joblib) must be present in the project root.
    """
    if model is None:
        raise HTTPException(
            status_code=503,
            detail=f"Model file not found at {MODEL_PATH}. Please place the trained model file."
        )

    try:
        # Convert Pydantic model to a list of values in the correct order
        # The order must match the feature order used during model training
        features = [[
            car.title,
            car.price,
            car.city,
            car.model,
            car.mileage,
            car.fuel_type,
            car.transmission,
            car.registered,
            car.color,
            car.assembly,
            car.engine_capacity,
            car.post_date,
            car.price_category,
            car.mileage_category,
            car.post_day_of_week,
            car.vehicle_age,
        ]]

        # Make prediction
        prediction = model.predict(features)

        return PredictionResponse(
            predicted_price=float(prediction[0]),
            input_features=car
        )

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Prediction failed: {str(e)}"
        )


@app.get("/health")
async def health_check():
    """Health check endpoint to verify model is loaded."""
    return {
        "status": "healthy" if model is not None else "model_not_loaded",
        "model_path": MODEL_PATH,
        "model_loaded": model is not None
    }
