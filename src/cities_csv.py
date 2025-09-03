cities = [
    "Birmingham", "Montgomery", "Mobile", "Huntsville", "Tuscaloosa",
    "Anchorage", "Fairbanks", "Juneau",
    "Phoenix", "Tucson", "Flagstaff", "Sedona","Mesa",
    "Little Rock", "Fayetteville",
    "Los Angeles", "San Francisco", "San Diego", "Sacramento",
    "Denver", "Colorado Springs", "Boulder",
    "Hartford", "New Haven",
    "Wilmington-dl", "Dover-dl",
    "Miami", "Orlando", "Tampa", "Jacksonville",
    "Atlanta", "Savannah", "Augusta",
    "Honolulu", "Hilo", "Maui",
    "Boise", "Idaho Falls",
    "Chicago", "Springfield",
    "Indianapolis", "Fort Wayne", "Bloomington",
    "Des Moines", "Cedar Rapids", "Iowa City",
    "Wichita", "Kansas City", "Topeka",
    "Louisville", "Lexington",
    "New Orleans", "Baton Rouge", "Shreveport",
    "Portland", "Bangor", "Augusta",
    "Baltimore", "Annapolis",
    "Boston", "Cambridge", "Worcester",
    "Detroit", "Grand Rapids", "Ann Arbor",
    "Minneapolis", "Saint Paul", "Duluth",
    "Jackson", "Gulfport",
    "Kansas City", "St. Louis", "Springfield",
    "Billings", "Missoula", "Bozeman",
    "Omaha", "Lincoln",
    "Las Vegas", "Reno",
    "Manchester", "Concord", "Portsmouth",
    "Newark", "Jersey City", "Atlantic City",
    "Albuquerque", "Santa Fe",
    "New York City", "Buffalo", "Rochester", "Albany", "Syracuse",
    "Charlotte", "Raleigh", "Durham", "Asheville",
    "Fargo", "Bismarck",
    "Cleveland", "Columbus", "Cincinnati", "Toledo",
    "Oklahoma City", "Tulsa",
    "Portland", "Eugene", "Salem",
    "Philadelphia", "Pittsburgh", "Harrisburg",
    "Providence", "Newport",
    "Charleston", "Columbia", "Greenville",
    "Sioux Falls", "Rapid City",
    "Nashville", "Memphis", "Knoxville", "Chattanooga",
    "Houston", "Dallas", "Austin", "San Antonio", "Fort Worth",
    "Salt Lake City", "Provo", "Park City",
    "Burlington", "Montpelier",
    "Richmond", "Virginia Beach", "Norfolk", "Charlottesville",
    "Seattle", "Spokane", "Tacoma",
    "Charleston", "Morgantown",
    "Milwaukee", "Madison", "Green Bay",
    "Cheyenne", "Casper", "Jackson", "San jose", "Oakland", "fresno", "Anaheim",
]

import csv

# write to CSV
with open("/Users/tharunkumar/Documents/VSCODE_WORKSPACE/fandango-gcp/src/data/cities.csv", "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["city"])  # header
    for city in cities:
        writer.writerow([city])

print("✅ Wrote cities.csv with", len(cities), "rows")
