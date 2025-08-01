FRONT = 0.54
BACK = 0.42
YOUR_REPO = repo.onl

default:
	echo "HI"

front-ss: 
	docker build -f Dockerfile.front-ss -t mons-front-ss:v${FRONT} --platform linux/amd64   .
	docker tag mons-front-ss:v${FRONT} ${YOUR_REPO}/mons/front-ss:v${FRONT}
	docker push ${YOUR_REPO}/mons/front-ss:v${FRONT}

back: 
	docker build -f Dockerfile.back -t mons-back:v${BACK} --platform linux/amd64   .
	docker tag mons-back:v${BACK} ${YOUR_REPO}/mons/back:v${BACK}
	docker push ${YOUR_REPO}/mons/back:v${BACK}
