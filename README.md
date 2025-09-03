export REGION=$(gcloud config get-value project)
export PROJECT_ID = 
export REPO = 


docker build -t ${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/fandango:0.2.0 .
docker push us-west4-docker.pkg.dev/get-started-470020/fandango-scraper-repo/fandango:0.2.0 .



docker buildx build --platform linux/amd64,linux/arm64 \
  -t us-west4-docker.pkg.dev/get-started-470020/fandango-scraper-repo/fandango:0.2.7 .


SEE AVAILABLE TAGS:
gcloud artifacts docker images list \
  us-west4-docker.pkg.dev/get-started-470020/fandango-scraper-repo \
  --include-tags


BUILD IMAGE

export IMAGE=us-west4-docker.pkg.dev/get-started-470020/fandango-scraper-repo/fandango:0.2.9
docker buildx build --platform linux/amd64,linux/arm64 -t "$IMAGE" --push .

SANITY CHECK IF IMAGE EXISTS:
gcloud artifacts docker images describe \
  us-west4-docker.pkg.dev/get-started-470020/fandango-scraper-repo/fandango-fetch:0.0.1


export REGION=us-west4
export PROJECT_ID=get-started-470020
export REPO=fandango-scraper-repo
export IMAGE=${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/fandango-fetch:1.0.4

docker buildx build --platform linux/amd64,linux/arm64 -t "$IMAGE" --push .



kubectl -n fandango get pods
kubectl -n fandango get jobs
kubectl -n fandango logs -f 


kubectl -n fandango apply -f k8s/job-1
kubectl -n fandango logs -f job/fetch-urls-by-state
kubectl -n fandango delete job/fetch-urls-by-state


kubectl -n fandango patch job fetch-urls-by-state -p '{"spec":{"parallelism":15}}'

LIST OF CLUSTERS:
gcloud container clusters list \
  --project get-started-470020 \
  --format="table(name,location,locationType,status)"


FETCH KUBE CREDS FOR FANDANGO_TEST_CLUSTER:

gcloud container clusters get-credentials fandango-test-cluster \
  --region us-west4-a \
  --project get-started-470020


kubectl config use-context gke_get-started-470020_us-west4-a_fandango-test-cluster


GET THE TOTAL URLS :
gsutil cp gs://fandango-results-bucket/urls/2025-09-24/all_urls.csv - | wc -l