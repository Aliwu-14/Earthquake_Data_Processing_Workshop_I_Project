"""Cluster earthquake locations on a 3D unit sphere using K-means."""

from pathlib import Path

import numpy as np
import pandas as pd


# Resolve directory paths relative to this script's location.
STAGE_DIR = Path(__file__).resolve().parent
CLEANED_DATA = STAGE_DIR.parent / "1.datacleaning" / "earthquake_only.csv"


class KMeans:
    """Implement K-means clustering using NumPy."""

    def __init__(self, k=6, max_iters=100, tol=1e-4, random_state=42):
        """Initialize clustering hyperparameters and centroid state."""
        self.k = k
        self.max_iters = max_iters
        self.tol = tol
        self.random_state = random_state
        self.centroids = None

    def fit(self, X):
        """Find cluster centers and assign training points to clusters."""
        # Convert input to a float array and validate shape and finiteness.
        X = np.asarray(X, dtype=float)
        if X.ndim != 2 or X.shape[1] == 0 or not np.isfinite(X).all():
            raise ValueError("X must be a two-dimensional array of finite numbers.")

        # Sample distinct coordinate vectors so the initial centroids do not repeat.
        unique_points = np.unique(X, axis=0)
        if not 1 <= self.k <= len(unique_points):
            raise ValueError("k must be between 1 and the number of unique points.")

        # Randomly select k unique points as the starting centroids.
        rng = np.random.default_rng(self.random_state)
        indices = rng.choice(len(unique_points), size=self.k, replace=False)
        self.centroids = unique_points[indices].copy()

        # Iteratively assign points to the nearest centroid and recompute centroids.
        for _ in range(self.max_iters):
            labels = self.predict(X)
            old_centroids = self.centroids
            new_centroids = old_centroids.copy()

            # Update each centroid to the mean of its assigned points; empty clusters keep their previous centroid.
            for group in range(self.k):
                cluster = X[labels == group]
                if len(cluster) > 0:
                    new_centroids[group] = cluster.mean(axis=0)

            # Stop early when centroid shifts fall within the absolute tolerance.
            self.centroids = new_centroids
            if np.allclose(old_centroids, self.centroids, atol=self.tol, rtol=0):
                break

        # Recompute final cluster labels and group points after convergence.
        self.labels = self.predict(X)
        self.clusters = [X[self.labels == group] for group in range(self.k)]
        return self

    def predict(self, X):
        """Return the closest cluster index for each input point."""
        # Ensure the model has been fitted before predicting.
        if self.centroids is None:
            raise ValueError("Call fit() before predict().")

        # Prepare input array and allocate the point-to-centroid distance matrix.
        X = np.asarray(X, dtype=float)
        distances = np.empty((len(X), self.k))

        # Compute squared Euclidean distances (preserves nearest-centroid ordering without square roots).
        for group in range(self.k):
            difference = X - self.centroids[group]
            distances[:, group] = np.sum(difference ** 2, axis=1)

        # Return the index of the closest centroid for each point.
        return np.argmin(distances, axis=1)


def to_sphere(longitude, latitude):
    """Convert longitude and latitude in degrees to unit-sphere coordinates."""
    # Convert geographic angles from degrees to radians.
    lon = np.radians(longitude)
    lat = np.radians(latitude)

    # Project spherical angles onto 3D unit-sphere Cartesian coordinates.
    x = np.cos(lat) * np.cos(lon)
    y = np.cos(lat) * np.sin(lon)
    z = np.sin(lat)
    return np.column_stack([x, y, z])


def main():
    """Load earthquake data, run spherical K-means clustering, and save results."""
    # Load the cleaned earthquake dataset.
    earthquakes = pd.read_csv(CLEANED_DATA)

    # Parse coordinates and flag rows within valid geographic bounds.
    longitude = pd.to_numeric(earthquakes["Longitude"], errors="coerce")
    latitude = pd.to_numeric(earthquakes["Latitude"], errors="coerce")
    valid = longitude.between(-180, 180) & latitude.between(-90, 90)

    # Project valid coordinates onto the unit sphere (keeps points across the date line close) and fit K-means.
    X = to_sphere(longitude.loc[valid], latitude.loc[valid])
    model = KMeans(k=6, max_iters=100, tol=1e-4, random_state=42)
    model.fit(X)

    # Assign cluster labels to valid rows while leaving invalid coordinate rows as <NA>.
    earthquakes["Cluster"] = pd.Series(
        pd.NA, index=earthquakes.index, dtype="Int64"
    )
    earthquakes.loc[valid, "Cluster"] = model.labels

    # Print overall earthquake counts per cluster.
    print("Earthquake counts by cluster:")
    print(earthquakes["Cluster"].value_counts(dropna=False).sort_index())

    # Summarize and print annual cluster counts for 2010 through 2012.
    annual_counts = (
        earthquakes.groupby(["year", "Cluster"])
        .size()
        .unstack(fill_value=0)
    )
    print("\nAnnual counts by cluster, 2010 to 2012:")
    print(annual_counts.loc[2010:2012])

    # Export the clustered dataset to CSV.
    output_file = STAGE_DIR / "earthquake_kmeans.csv"
    earthquakes.to_csv(output_file, index=False)
    print(f"\nSaved: {output_file}")


# Execute the clustering pipeline when run as a script.
if __name__ == "__main__":
    main()
